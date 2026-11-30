"""Run folders and runs_log.csv written by `rfcomp analyze` (tmp dirs only, see conftest.py)."""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
import os
import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from rfcomp import __version__
from rfcomp.cli import app
from rfcomp.limits import load
from rfcomp.reports import run_outputs as ro
from rfcomp.reports.console import fmt_margin
from rfcomp.reports.run_outputs import CHECKS_COLUMNS, LOG_COLUMNS

EX = Path(__file__).parents[1] / "examples" / "halow"
PASS = EX / "halow_bw6_500p5khz_pass.csv"
FAIL = EX / "halow_bw6_499p5khz_fail.csv"
EDGE_FAIL = EX / "halow_sim_1mhz_902p5_24dbm_fail.csv"  # RBW in the file header
SUFFIXES = ("_plot.png", "_checks.csv", "_run.json", "_trace_used.csv")
NAME_RE = re.compile(r"^\d{8}-\d{6}_halow_bw6_500p5khz_pass_[0-9a-f]{6}$")
runner = CliRunner()


def analyze(out: Path | None, trace: Path, *extra: str):
    args = ["analyze", str(trace), "--tech", "halow", "--antenna-gain", "6"]
    if out is not None:
        args += ["--out", str(out)]
    if trace != EDGE_FAIL:
        args += ["--rbw", "100"]
    return runner.invoke(app, [*args, *extra])


def rows(path: Path) -> list[dict[str, str]]:
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def header(path: Path) -> list[str]:
    with open(path, newline="", encoding="utf-8") as fh:
        return next(csv.reader(fh))


def run_dirs(root: Path) -> list[Path]:
    return sorted(p for p in root.iterdir() if p.is_dir())


# --- root ----------------------------------------------------------------------------------------
def test_default_root_is_home_rfcomp_results(_isolated_home: Path) -> None:
    root = _isolated_home / "rfcomp-results"
    assert not root.exists()
    r = analyze(None, PASS)
    assert r.exit_code == 0, r.output
    (d,) = run_dirs(root)
    assert f"Results: {d}" in r.output


def test_root_created_when_missing(tmp_path: Path) -> None:
    root = tmp_path / "new" / "nested" / "results"
    assert analyze(root, PASS).exit_code == 0
    assert root.is_dir() and len(run_dirs(root)) == 1


def test_out_expands_tilde(_isolated_home: Path) -> None:
    analyze(Path("~/bench-results"), PASS)
    assert len(run_dirs(_isolated_home / "bench-results")) == 1


def test_existing_runs_and_files_untouched(tmp_path: Path) -> None:
    root = tmp_path / "root"
    old = root / "20250101-000000_halow_old_abcdef"
    old.mkdir(parents=True)
    keep = old / "20250101-000000_halow_old_abcdef_checks.csv"
    keep.write_text("original\n")
    other = root / "notes.txt"
    other.write_text("mine\n")
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in (keep, other)}
    analyze(root, PASS)
    analyze(root, FAIL)
    for p, (data, mtime) in before.items():
        assert p.read_bytes() == data and p.stat().st_mtime_ns == mtime
    assert len(run_dirs(root)) == 3
    assert not [p for p in root.iterdir() if p.name.startswith(".")]  # no temp leftovers


# --- names and files ------------------------------------------------------------------------------
def test_run_name_format_and_every_file_prefixed(tmp_path: Path) -> None:
    analyze(
        tmp_path,
        PASS,
        "--operator",
        "alex",
        "--dut",
        "DUT-7",
        "--notes",
        "bench 2",
        "--center",
        "915",
    )
    (d,) = run_dirs(tmp_path)
    assert NAME_RE.match(d.name), d.name  # stem starts with "halow": no doubled prefix
    assert sorted(p.name for p in d.iterdir()) == sorted(d.name + s for s in SUFFIXES)
    run_id = d.name[-6:]

    assert header(d / f"{d.name}_checks.csv") == CHECKS_COLUMNS
    checks = rows(d / f"{d.name}_checks.csv")
    assert checks[0]["check"] == "6 dB bandwidth"
    assert all(c["run_id"] == run_id for c in checks)
    assert header(d / f"{d.name}_trace_used.csv") == ["freq_MHz", "amp_dBm"]
    assert len(rows(d / f"{d.name}_trace_used.csv")) == 2001
    doc = json.loads((d / f"{d.name}_run.json").read_text(encoding="utf-8"))
    assert doc["run"]["run_name"] == d.name and doc["run"]["run_id"] == run_id
    assert doc["run"]["results_folder"] == str(d.resolve())


def test_tech_prefix_added_when_stem_lacks_it() -> None:
    now = dt.datetime(2026, 11, 30, 9, 5, 7)
    assert ro.run_name(now, "halow", "bench_trace", "a1b2c3") == (
        "20261130-090507_halow_bench_trace_a1b2c3"
    )
    assert ro.run_name(now, "halow", "halow_x", "a1b2c3") == "20261130-090507_halow_x_a1b2c3"
    assert ro.run_name(now, "halow", "halowish", "a1b2c3") == (
        "20261130-090507_halow_halowish_a1b2c3"
    )


def test_two_runs_in_the_same_second_get_distinct_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixed = dt.datetime(2026, 11, 30, 9, 5, 7).astimezone()
    monkeypatch.setattr(ro, "now_local", lambda: fixed)
    analyze(tmp_path, PASS)
    analyze(tmp_path, PASS)
    names = [d.name for d in run_dirs(tmp_path)]
    assert len(names) == 2 and len(set(names)) == 2
    assert all(n.startswith("20261130-090507_halow_bw6_500p5khz_pass_") for n in names)


def test_name_clash_regenerates_run_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fixed = dt.datetime(2026, 11, 30, 9, 5, 7).astimezone()
    ids = iter(["aaaaaa", "aaaaaa", "bbbbbb"])
    monkeypatch.setattr(ro, "now_local", lambda: fixed)
    monkeypatch.setattr(ro, "new_run_id", lambda: next(ids))
    analyze(tmp_path, PASS)
    analyze(tmp_path, PASS)
    assert [d.name[-6:] for d in run_dirs(tmp_path)] == ["aaaaaa", "bbbbbb"]


def test_out_dir_name_never_overwrites(tmp_path: Path) -> None:
    assert analyze(tmp_path, PASS, "--out-dir-name", "bench").exit_code == 0
    r = analyze(tmp_path, PASS, "--out-dir-name", "bench")
    assert r.exit_code == 2 and "never overwritten" in r.output
    (d,) = run_dirs(tmp_path)
    assert {p.name for p in d.iterdir()} == {"bench" + s for s in SUFFIXES}


@pytest.mark.parametrize("bad", ["../escape", "a/b", " ", ".hidden"])
def test_out_dir_name_must_be_plain(tmp_path: Path, bad: str) -> None:
    assert analyze(tmp_path, PASS, "--out-dir-name", bad).exit_code == 2


def test_plot_exists_and_is_non_empty(tmp_path: Path) -> None:
    analyze(tmp_path, EDGE_FAIL)
    (d,) = run_dirs(tmp_path)
    png = (d / f"{d.name}_plot.png").read_bytes()
    assert len(png) > 10_000 and png[:8] == b"\x89PNG\r\n\x1a\n"
    assert int.from_bytes(png[16:20], "big") == 1600
    assert int.from_bytes(png[20:24], "big") == 900


def test_no_plot(tmp_path: Path) -> None:
    analyze(tmp_path, PASS, "--no-plot")
    (d,) = run_dirs(tmp_path)
    assert not (d / f"{d.name}_plot.png").exists()
    assert (d / f"{d.name}_checks.csv").exists()


def test_trace_used_has_offset_applied(tmp_path: Path) -> None:
    analyze(tmp_path, PASS, "--offset", "10")
    (d,) = run_dirs(tmp_path)
    used = rows(d / f"{d.name}_trace_used.csv")
    f0, a0 = (float(x) for x in PASS.read_text().splitlines()[0].split(","))
    assert (float(used[0]["freq_MHz"]), float(used[0]["amp_dBm"])) == (f0, a0 + 10)


def test_fail_run_checks_csv_shows_failing_check(tmp_path: Path) -> None:
    assert analyze(tmp_path, FAIL).exit_code == 1
    (d,) = run_dirs(tmp_path)
    failed = [c for c in rows(d / f"{d.name}_checks.csv") if c["result"] == "FAIL"]
    assert [c["check"] for c in failed] == ["6 dB bandwidth"]
    assert failed[0]["limit"] == "500000.0" and float(failed[0]["margin"]) < 0
    assert failed[0]["cite"] == "47 CFR §15.247(a)(2)"


# --- operator -------------------------------------------------------------------------------------
def test_operator_from_env_then_os_user(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ro.getpass, "getuser", lambda: "os-user")
    analyze(tmp_path, PASS)
    monkeypatch.setenv("RFCOMP_OPERATOR", "env-op")
    analyze(tmp_path, PASS)
    analyze(tmp_path, PASS, "--operator", "flag-op")
    ops = sorted(r["operator"] for r in rows(tmp_path / "runs_log.csv"))
    assert ops == ["env-op", "flag-op", "os-user"]


# --- runs log -------------------------------------------------------------------------------------
def test_runs_log_columns_and_values(tmp_path: Path) -> None:
    analyze(tmp_path, EDGE_FAIL, "--operator", "alex", "--dut", "DUT-7", "--center", "902.5")
    (d,) = run_dirs(tmp_path)
    assert header(tmp_path / "runs_log.csv") == LOG_COLUMNS
    (log,) = rows(tmp_path / "runs_log.csv")
    assert log["run_name"] == d.name and log["run_id"] == d.name[-6:]
    assert log["results_folder"] == str(d.resolve())
    assert log["failed_checks"] == "Band edge (peak); 20 dB BW in band"
    assert (log["verdict"], log["n_fail"], log["rbw_source"]) == ("FAIL", "2", "file")
    assert (log["operator"], log["dut"], log["center_MHz"]) == ("alex", "DUT-7", "902.5")
    assert log["input_sha256"] == hashlib.sha256(EDGE_FAIL.read_bytes()).hexdigest()
    assert log["rfcomp_version"] == __version__ and log["limits_version"] == load().version
    assert log["git_commit"]


def test_runs_log_newest_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    times = iter([dt.datetime(2026, 11, 30, 9, 0, s).astimezone() for s in (1, 2, 3)])
    monkeypatch.setattr(ro, "now_local", lambda: next(times))
    for trace in (PASS, FAIL, PASS):
        analyze(tmp_path, trace)
    log = rows(tmp_path / "runs_log.csv")
    assert [r["run_name"][:15] for r in log] == [
        "20261130-090003",
        "20261130-090002",
        "20261130-090001",
    ]


def test_log_rebuilt_after_deletion(tmp_path: Path) -> None:
    import shutil

    analyze(tmp_path, PASS)
    analyze(tmp_path, FAIL)
    assert len(rows(tmp_path / "runs_log.csv")) == 2
    gone = next(d for d in run_dirs(tmp_path) if "499p5" in d.name)
    shutil.rmtree(gone)
    r = runner.invoke(app, ["log", "rebuild", "--out", str(tmp_path)])
    assert r.exit_code == 0 and "1 run" in r.output
    (log,) = rows(tmp_path / "runs_log.csv")
    assert "500p5" in log["run_name"]
    # the next run also rebuilds from the folders
    analyze(tmp_path, FAIL)
    assert len(rows(tmp_path / "runs_log.csv")) == 2


def test_log_rebuild_skips_non_run_folders(tmp_path: Path) -> None:
    analyze(tmp_path, PASS)
    (tmp_path / "scratch").mkdir()
    r = runner.invoke(app, ["log", "rebuild", "--out", str(tmp_path)])
    assert r.exit_code == 0
    assert "Skipped scratch" in r.output
    assert len(rows(tmp_path / "runs_log.csv")) == 1


def test_log_rebuild_missing_root(tmp_path: Path) -> None:
    r = runner.invoke(app, ["log", "rebuild", "--out", str(tmp_path / "nope")])
    assert r.exit_code == 2


def test_failed_rebuild_warns_but_run_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(root: Path):
        raise OSError("disk full")

    monkeypatch.setattr(ro, "rebuild_log", boom)
    r = analyze(tmp_path, PASS)
    assert r.exit_code == 0
    assert "Warning: runs log not rebuilt (disk full)" in r.output
    (d,) = run_dirs(tmp_path)
    assert (d / f"{d.name}_run.json").exists()


def test_log_replace_leaves_no_temp_files(tmp_path: Path) -> None:
    analyze(tmp_path, PASS)
    assert [p.name for p in tmp_path.iterdir() if p.is_file()] == ["runs_log.csv"]
    assert not any(n.startswith(".") for n in os.listdir(tmp_path))


# --- margin display -------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("margin", "unit", "shown"),
    [
        (-0.004, "dB", "<0.01 over"),
        (-1e-9, "dB", "<0.01 over"),
        (-0.005, "dB", "-0.01 dB"),
        (0.0, "dB", "0.00 dB"),
        (0.004, "dB", "0.00 dB"),
        (-0.0004, "kHz", "<0.001 over"),
        (-0.4, "Hz", "<0.001 over"),  # Hz is shown as kHz
        (-500.0, "Hz", "-0.500 kHz"),
        (None, "dB", "—"),
    ],
)
def test_margin_display_at_the_limit(margin: float | None, unit: str, shown: str) -> None:
    assert fmt_margin(margin, unit) == shown


def test_cli_shows_less_than_over_for_a_hair_over_fail(tmp_path: Path) -> None:
    # the 30 dBm legacy simulation integrates to a hair over 30 dBm: FAIL, margin rounds to 0
    import numpy as np

    g = Path(__file__).parent / "golden" / "halow"
    case = next(
        c
        for c in json.loads((g / "bandwidth.json").read_text())["cases"]
        if c["id"] == "sim-halow1-default"
    )
    t = json.loads((g / "traces.json").read_text())[case["trace"]["sha256"]]
    p = tmp_path / "sim30.csv"
    p.write_text("".join(f"{x!r},{y!r}\n" for x, y in zip(t["f"], t["a"], strict=True)))
    r = runner.invoke(
        app,
        [
            "analyze",
            str(p),
            "--tech",
            "halow",
            "--antenna-gain",
            "6",
            "--rbw",
            "100",
            "--out",
            str(tmp_path / "out"),
            "--no-plot",
        ],
    )
    row = next(line for line in r.output.splitlines() if line.startswith("Channel power"))
    assert "<0.01 over" in row and "FAIL" in row and "-0.00" not in row
    assert np.isfinite(float(case["raw"]["channelPower"]["result"]))
