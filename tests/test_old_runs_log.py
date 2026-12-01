"""A results root whose runs_log.csv was written by an older rfcomp (v0.2.2 header)."""

from __future__ import annotations

import csv
import json
import logging
import os
from pathlib import Path

import pytest
from typer.testing import CliRunner
from web_helpers import REPO, client

from rfcomp import api
from rfcomp.api import models as m
from rfcomp.cli import app as cli_app
from rfcomp.reports import device_report as dr
from rfcomp.reports import run_outputs as ro
from rfcomp.web import views

#: runs_log.csv header of rfcomp v0.2.2 (no band / sub_band / channel / class columns)
V022_COLUMNS = [
    "run_name", "run_id", "timestamp_local", "timestamp_utc", "operator", "dut", "center_MHz",
    "notes", "tech", "input_file", "input_sha256", "points", "span_start_MHz", "span_stop_MHz",
    "rbw_kHz", "rbw_source", "offset_dB", "offset_source", "offset_file", "offset_file_sha256",
    "antenna_gain_dBi", "method", "verdict", "n_fail", "rfcomp_version", "git_commit",
    "limits_version", "failed_checks", "results_folder",
]  # fmt: skip
DUT = "Old HaLow board"
TRACE = REPO / "examples" / "halow" / "halow_sim_1mhz_915_24dbm_pass.csv"
PAGES = (
    ["/", "/analyze", "/coloc", "/history", "/reports", "/healthz"]
    + [f"/analyze?tech={t.value}" for t in m.Tech]
    + [f"/coloc?cmd={c}" for c in ("im", "mpe", "plan")]
)


def _write_log(root: Path, columns: list[str], rows: list[dict[str, object]]) -> None:
    with open(root / ro.LOG_NAME, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def _header(root: Path) -> list[str]:
    with open(root / ro.LOG_NAME, newline="", encoding="utf-8") as fh:
        return next(csv.reader(fh))


@pytest.fixture
def old_root(tmp_path: Path) -> tuple[Path, str]:
    """One HaLow run whose run.json and runs_log.csv look as v0.2.2 wrote them."""
    root = tmp_path / "results"
    out = api.analyze(
        m.AnalyzeInput(trace=TRACE, tech=m.Tech.halow, antenna_gain=6, center=915),
        m.RunOptions(out=root, operator="old", dut=DUT),
    )
    name = out.run_dir.name
    rj = out.run_dir / f"{name}_run.json"
    doc = json.loads(rj.read_text(encoding="utf-8"))
    doc["run"] = {k: v for k, v in doc["run"].items() if k in V022_COLUMNS}
    doc["run"]["rfcomp_version"] = "0.2.2"
    rj.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    _write_log(root, V022_COLUMNS, [doc["run"]])
    return root, name


def test_fixture_log_is_old(old_root: tuple[Path, str]) -> None:
    root, _ = old_root
    assert _header(root) == V022_COLUMNS
    assert "band" not in _header(root)


@pytest.mark.parametrize("url", ["/", "/history"])
def test_home_and_history_list_the_run(url: str, old_root: tuple[Path, str]) -> None:
    root, name = old_root
    r = client(root).get(url)
    assert r.status_code == 200
    assert f'href="/runs/{name}"' in r.text
    assert _header(root) == ro.LOG_COLUMNS  # upgraded on disk


@pytest.mark.parametrize("url", PAGES)
def test_every_page_on_an_old_log(url: str, tmp_path: Path, old_root: tuple[Path, str]) -> None:
    root, name = old_root
    assert client(root).get(url).status_code == 200
    _write_log(root, V022_COLUMNS, [])  # also with an old, empty log
    assert client(root).get(url).status_code == 200


def test_run_page_on_an_old_run(old_root: tuple[Path, str]) -> None:
    root, name = old_root
    r = client(root).get(f"/runs/{name}")
    assert r.status_code == 200 and "Overall: PASS" in r.text


def test_upgrade_logs_one_line(
    old_root: tuple[Path, str], caplog: pytest.LogCaptureFixture
) -> None:
    root, name = old_root
    with caplog.at_level(logging.WARNING, logger="rfcomp"):
        rows = ro.read_log(root)
        ro.read_log(root)  # already upgraded: silent
    assert [r["run_name"] for r in rows] == [name]
    assert list(rows[0]) == ro.LOG_COLUMNS
    (rec,) = caplog.records
    assert rec.getMessage().startswith(f"Upgraded {root / ro.LOG_NAME}: old header (29 columns)")


def test_report_cli_on_an_old_log(old_root: tuple[Path, str]) -> None:
    root, name = old_root
    r = CliRunner().invoke(cli_app, ["report", "--dut", DUT, "--out", str(root)])
    assert r.exit_code == 0, r.output
    assert f"report · {DUT}: 1 run\n" in r.output
    assert "Overall: PASS" in r.output
    (rep,) = views.list_reports(root)
    assert [x["run_name"] for x in rep["runs"]] == [name]
    assert _header(root) == ro.LOG_COLUMNS


def test_report_web_on_an_old_log(old_root: tuple[Path, str]) -> None:
    root, _ = old_root
    r = client(root).post("/reports", data={"dut": DUT, "prepared_by": "t"})
    assert r.status_code == 200 and "· 1 run" in r.text


def test_read_only_root_falls_back_in_memory(
    old_root: tuple[Path, str], caplog: pytest.LogCaptureFixture
) -> None:
    if os.geteuid() == 0:
        pytest.skip("root can write anywhere")
    root, name = old_root
    before = (root / ro.LOG_NAME).read_bytes()
    root.chmod(0o555)
    try:
        with caplog.at_level(logging.WARNING, logger="rfcomp"):
            rows = ro.read_log(root)
        assert [r["run_name"] for r in rows] == [name]
        assert list(rows[0]) == ro.LOG_COLUMNS
        assert rows[0]["band"] == "" and rows[0]["verdict"] == "PASS"
        assert "not rebuilt" in caplog.records[0].getMessage()
        assert (root / ro.LOG_NAME).read_bytes() == before  # untouched
        for url in ("/", "/history"):
            r = client(root).get(url)
            assert r.status_code == 200 and f'href="/runs/{name}"' in r.text
        assert dr.select_runs(root, dr.Selection(dut=DUT))[0].name == name
    finally:
        root.chmod(0o755)


def test_log_with_extra_unknown_columns(old_root: tuple[Path, str]) -> None:
    root, name = old_root
    run = json.loads((root / name / f"{name}_run.json").read_text())["run"]
    _write_log(root, [*ro.LOG_COLUMNS, "future_column"], [{**run, "future_column": "x"}])
    rows = ro.read_log(root)
    assert [r["run_name"] for r in rows] == [name]
    assert _header(root) == ro.LOG_COLUMNS
    assert client(root).get("/history").status_code == 200


def test_extra_columns_read_only_are_dropped(old_root: tuple[Path, str]) -> None:
    if os.geteuid() == 0:
        pytest.skip("root can write anywhere")
    root, name = old_root
    run = json.loads((root / name / f"{name}_run.json").read_text())["run"]
    _write_log(root, ["future_column", *V022_COLUMNS], [{**run, "future_column": "x"}])
    root.chmod(0o555)
    try:
        (row,) = ro.read_log(root)
        assert list(row) == ro.LOG_COLUMNS and row["run_name"] == name
    finally:
        root.chmod(0o755)


def test_current_log_is_not_rewritten(tmp_path: Path) -> None:
    out = api.analyze(
        m.AnalyzeInput(trace=TRACE, tech=m.Tech.halow, antenna_gain=6),
        m.RunOptions(out=tmp_path, plot=False),
    )
    log = tmp_path / ro.LOG_NAME
    mtime = log.stat().st_mtime_ns
    assert [r["run_name"] for r in ro.read_log(tmp_path)] == [out.run_dir.name]
    assert log.stat().st_mtime_ns == mtime
