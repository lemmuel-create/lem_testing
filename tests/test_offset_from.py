"""`rfcomp analyze --offset-from <vna.csv>` (synthetic VNA fixture; tmp dirs only)."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from rfcomp.cli import app
from rfcomp.core.vna import VnaError, load_sweep

EX = Path(__file__).parents[1] / "examples" / "halow"
PASS = EX / "halow_bw6_500p5khz_pass.csv"  # measured 6 dB centre exactly 915.000 MHz
runner = CliRunner()

# S21: -30 dB at 900, -32 at 910, -36 at 920 MHz (offset = -S21)
VNA = """# synthetic test sweep
freq_MHz,S11_dB,S21_dB,S12_dB,S22_dB
900,-20,-30,-31,-21
910,-20,-32,-33,-21
920,-20,-36,-37,-21
"""


@pytest.fixture
def vna_csv(tmp_path: Path) -> Path:
    p = tmp_path / "sweep.csv"
    p.write_text(VNA)
    return p


def analyze(tmp_path: Path, *extra: str):
    args = [
        "analyze",
        str(PASS),
        "--tech",
        "halow",
        "--antenna-gain",
        "6",
        "--rbw",
        "100",
        "--out",
        str(tmp_path / "out"),
        "--no-plot",
        "--json",
    ]
    return runner.invoke(app, [*args, *extra])


def log_rows(tmp_path: Path) -> list[dict[str, str]]:
    with open(tmp_path / "out" / "runs_log.csv", newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def settings(r) -> dict:
    # a 30+ dB offset pushes channel power over 30 dBm, so the verdict may be FAIL (exit 1)
    assert r.exit_code in (0, 1), r.output
    return json.loads(r.output)["settings"]


# --- interpolation ------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("center", "expected"),
    [("905", 31.0), ("910", 32.0), ("917.5", 35.0), ("900", 30.0), ("920", 36.0)],
)
def test_interpolates_linearly_between_points(
    tmp_path: Path, vna_csv: Path, center: str, expected: float
) -> None:
    s = settings(analyze(tmp_path, "--offset-from", str(vna_csv), "--center", center))
    assert s["offsetDb"] == pytest.approx(expected, abs=1e-12)
    assert s["offsetAtMHz"] == float(center)


def test_uses_measured_centre_without_center(tmp_path: Path, vna_csv: Path) -> None:
    s = settings(analyze(tmp_path, "--offset-from", str(vna_csv)))
    assert s["offsetAtMHz"] == pytest.approx(915.0, abs=1e-9)  # measured 6 dB centre
    assert s["offsetDb"] == pytest.approx(34.0, abs=1e-9)  # 32 + 4·(5/10)


def test_center_wins_over_measured_centre(tmp_path: Path, vna_csv: Path) -> None:
    s = settings(analyze(tmp_path, "--offset-from", str(vna_csv), "--center", "905"))
    assert s["measuredCenterMHz"] == pytest.approx(915.0, abs=1e-9)
    assert s["offsetAtMHz"] == 905.0 and s["offsetDb"] == pytest.approx(31.0)


def test_offset_is_applied_to_the_trace(tmp_path: Path, vna_csv: Path) -> None:
    r = analyze(tmp_path, "--offset-from", str(vna_csv), "--center", "905")
    doc = json.loads(r.output)
    power = next(c for c in doc["checks"] if c["detail"]["key"] == "power")
    base = json.loads(analyze(tmp_path, "--offset", "0").output)
    power0 = next(c for c in base["checks"] if c["detail"]["key"] == "power")
    assert power["value"] == pytest.approx(power0["value"] + 31.0, abs=1e-9)
    run_dir = Path(doc["run"]["results_folder"])
    first = next(csv.DictReader(open(run_dir / f"{run_dir.name}_trace_used.csv")))
    f0, a0 = (float(x) for x in PASS.read_text().splitlines()[0].split(","))
    assert float(first["amp_dBm"]) == a0 + 31.0


def test_offset_col(tmp_path: Path, vna_csv: Path) -> None:
    s = settings(
        analyze(
            tmp_path, "--offset-from", str(vna_csv), "--offset-col", "S12_dB", "--center", "905"
        )
    )
    assert s["offsetDb"] == pytest.approx(32.0) and s["offsetColumn"] == "S12_dB"


def test_header_line_shows_source(tmp_path: Path, vna_csv: Path) -> None:
    r = runner.invoke(
        app,
        [
            "analyze",
            str(PASS),
            "--tech",
            "halow",
            "--antenna-gain",
            "6",
            "--rbw",
            "100",
            "--out",
            str(tmp_path / "out"),
            "--no-plot",
            "--offset-from",
            str(vna_csv),
            "--center",
            "905",
        ],
    )
    assert f"offset 31.00 dB (from {vna_csv} at 905.000 MHz)" in r.output


# --- errors (exit 2) ----------------------------------------------------------------------------
def test_offset_and_offset_from_conflict(tmp_path: Path, vna_csv: Path) -> None:
    r = analyze(tmp_path, "--offset", "3", "--offset-from", str(vna_csv))
    assert r.exit_code == 2 and "not both" in r.output
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("center", ["899.999", "925"])
def test_frequency_outside_sweep(tmp_path: Path, vna_csv: Path, center: str) -> None:
    r = analyze(tmp_path, "--offset-from", str(vna_csv), "--center", center)
    assert r.exit_code == 2 and "outside the VNA sweep 900–920 MHz" in r.output


def test_measured_centre_outside_sweep(tmp_path: Path) -> None:
    p = tmp_path / "low.csv"
    p.write_text("freq_MHz,S21_dB\n900,-30\n905,-31\n")
    r = analyze(tmp_path, "--offset-from", str(p))
    assert r.exit_code == 2 and "915.000 MHz is outside" in r.output


def test_missing_column(tmp_path: Path, vna_csv: Path) -> None:
    r = analyze(tmp_path, "--offset-from", str(vna_csv), "--offset-col", "S99_dB")
    assert r.exit_code == 2 and "column 'S99_dB' not found" in r.output


def test_offset_col_needs_offset_from(tmp_path: Path) -> None:
    assert analyze(tmp_path, "--offset-col", "S21_dB").exit_code == 2


# --- log / run.json -----------------------------------------------------------------------------
def test_log_and_run_json_offset_columns(tmp_path: Path, vna_csv: Path) -> None:
    analyze(tmp_path)
    analyze(tmp_path, "--offset", "2.5")
    r = analyze(tmp_path, "--offset-from", str(vna_csv), "--center", "905")
    rows = {row["offset_source"]: row for row in log_rows(tmp_path)}
    assert set(rows) == {"none", "flag", "vna"}
    assert (rows["none"]["offset_dB"], rows["none"]["offset_file"]) == ("0.0", "")
    assert (rows["flag"]["offset_dB"], rows["flag"]["offset_file_sha256"]) == ("2.5", "")
    v = rows["vna"]
    assert v["offset_file"] == str(vna_csv)
    assert v["offset_file_sha256"] == hashlib.sha256(vna_csv.read_bytes()).hexdigest()
    assert float(v["offset_dB"]) == pytest.approx(31.0)
    run = json.loads(r.output)["run"]
    assert (run["offset_source"], run["offset_file"]) == ("vna", str(vna_csv))


# --- loader -------------------------------------------------------------------------------------
def test_loader_sorts_and_rejects_bad_sweeps(tmp_path: Path) -> None:
    p = tmp_path / "unsorted.csv"
    p.write_text("﻿freq_MHz, S21_dB\n920,-36\n900,-30\n\n910,-32\n")
    s = load_sweep(p)
    assert s.f_mhz.tolist() == [900, 910, 920] and s.offset_db(915) == pytest.approx(34.0)
    for body, msg in [
        ("freq_MHz,S21_dB\n900,-30\n900,-31\n", "duplicate"),
        ("freq_MHz,S21_dB\n900,-30\n", "at least 2"),
        ("freq_MHz,S21_dB\n900,x\n910,-31\n", "not a number"),
        ("f,S21_dB\n900,-30\n910,-31\n", "column 'freq_MHz' not found"),
    ]:
        p.write_text(body)
        with pytest.raises(VnaError, match=msg):
            load_sweep(p)
