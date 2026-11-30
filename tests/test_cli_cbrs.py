"""`rfcomp analyze --tech cbrs` (examples/cbrs traces; tmp dirs only, see conftest.py)."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from rfcomp.cli import app

EX = Path(__file__).parents[1] / "examples" / "cbrs"
EUD = EX / "cbrs_eud_sensor_pass.csv"
CAT_A = EX / "cbrs_catA_gateway_psd_fail.csv"
EUD_ARGS = [
    "--tech",
    "cbrs",
    "--class",
    "eud",
    "--bw",
    "10",
    "--channel-low",
    "3620",
    "--antenna-gain",
    "2",
]
CAT_A_ARGS = [
    "--tech",
    "cbrs",
    "--class",
    "catA",
    "--bw",
    "10",
    "--center",
    "3605",
    "--antenna-gain",
    "6",
    "--papr",
    "8.5",
]
runner = CliRunner()


def analyze(tmp_path: Path, trace: Path, *args: str):
    return runner.invoke(app, ["analyze", str(trace), *args, "--out", str(tmp_path / "out")])


def checks(r) -> dict:
    return {c["detail"]["key"]: c for c in json.loads(r.output)["checks"]}


def test_eud_sensor_passes(tmp_path: Path) -> None:
    r = analyze(tmp_path, EUD, *EUD_ARGS)
    assert r.exit_code == 0, r.output
    assert "Overall: PASS" in r.output
    assert "End user device (EUD), 10 MHz channel 3620.000–3630.000 MHz" in r.output
    assert "RBW 30 kHz (from file)" in r.output
    # near-edge worst point: the value names its 1 % EBW window next to the per-MHz limit
    assert "-30.01 dBm in 100.2 kHz (1% EBW window)  -13.00 dBm/MHz" in r.output


def test_cat_a_gateway_fails_on_psd_only(tmp_path: Path) -> None:
    r = analyze(tmp_path, CAT_A, *CAT_A_ARGS, "--json", "--no-plot")
    assert r.exit_code == 1
    ch = checks(r)
    failed = [k for k, c in ch.items() if c["status"] == "FAIL"]
    assert failed == ["psd1"]
    assert ch["eirp10"]["status"] == "PASS" and ch["mask"]["status"] == "PASS"
    assert ch["papr"]["status"] == "PASS"


def test_run_folder_plot_and_log_columns(tmp_path: Path) -> None:
    r = analyze(tmp_path, CAT_A, *CAT_A_ARGS, "--dut", "GW-1")
    assert r.exit_code == 1
    (d,) = [p for p in (tmp_path / "out").iterdir() if p.is_dir()]
    png = (d / f"{d.name}_plot.png").read_bytes()
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 10_000
    with open(tmp_path / "out" / "runs_log.csv", newline="", encoding="utf-8") as fh:
        (row,) = list(csv.DictReader(fh))
    assert (row["tech"], row["device_class"], row["bw_mhz"]) == ("cbrs", "catA", "10.0")
    assert (row["channel_low_MHz"], row["channel_high_MHz"], row["papr_db"]) == (
        "3600.0",
        "3610.0",
        "8.5",
    )
    assert row["failed_checks"] == "Max EIRP in any 1 MHz" and row["method"] == ""


def test_offset_from_uses_the_channel_centre(tmp_path: Path) -> None:
    vna = tmp_path / "vna.csv"
    vna.write_text("freq_MHz,S21_dB\n3500,-10\n3700,-12\n")
    r = analyze(tmp_path, EUD, *EUD_ARGS, "--offset-from", str(vna), "--json", "--no-plot")
    s = json.loads(r.output)["settings"]
    assert s["offsetAtMHz"] == 3625.0 and s["offsetDb"] == pytest.approx(11.25)


@pytest.mark.parametrize(
    ("args", "msg"),
    [
        (
            ["--tech", "cbrs", "--bw", "10", "--channel-low", "3620", "--antenna-gain", "2"],
            "needs --class and --bw",
        ),
        (
            ["--tech", "cbrs", "--class", "eud", "--bw", "10", "--antenna-gain", "2"],
            "exactly one of --channel-low or --center",
        ),
        ([*EUD_ARGS, "--center", "3625"], "exactly one of --channel-low or --center"),
        ([*EUD_ARGS[:5], "12", *EUD_ARGS[6:]], "--bw must be one of"),
        ([*EUD_ARGS, "--ndb", "20"], "only apply to --tech halow"),
        (["--tech", "halow", "--antenna-gain", "6", "--class", "eud"], "only apply to --tech cbrs"),
    ],
)
def test_bad_option_combinations_exit_2(tmp_path: Path, args: list[str], msg: str) -> None:
    r = analyze(tmp_path, EUD, *args)
    assert r.exit_code == 2 and msg in r.output
