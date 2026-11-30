"""`rfcomp analyze --tech lte` (examples/lte traces; tmp dirs only, see conftest.py)."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from rfcomp.cli import app

EX = Path(__file__).parents[1] / "examples" / "lte"
B66 = EX / "lte_b66_portable_pass.csv"
B13 = EX / "lte_b13_mobile_ps_fail.csv"
B66_ARGS = [
    "--tech",
    "lte",
    "--band",
    "B66",
    "--device",
    "portable",
    "--bw",
    "20",
    "--channel-low",
    "1720",
    "--antenna-gain",
    "2",
    "--papr",
    "7.5",
]
B13_ARGS = [
    "--tech",
    "lte",
    "--band",
    "B13",
    "--device",
    "mobile",
    "--bw",
    "10",
    "--center",
    "782",
    "--antenna-gain",
    "0",
]
runner = CliRunner()


def analyze(tmp_path: Path, trace: Path, *args: str):
    return runner.invoke(app, ["analyze", str(trace), *args, "--out", str(tmp_path / "out")])


def checks(r) -> dict:
    return {c["detail"]["key"]: c for c in json.loads(r.output)["checks"]}


def test_b66_portable_passes(tmp_path: Path) -> None:
    r = analyze(tmp_path, B66, *B66_ARGS)
    assert r.exit_code == 0, r.output
    assert "Overall: PASS" in r.output
    assert (
        "B66 AWS-1/3 (uplink 1710–1780 MHz), portable station, 20 MHz channel "
        "1720.000–1740.000 MHz, PAPR 7.5 dB" in r.output
    )
    assert "-13.00 dBm/200.1 kHz" in r.output  # limit shown in the near-edge window


def test_b13_mobile_fails_public_safety_only(tmp_path: Path) -> None:
    r = analyze(tmp_path, B13, *B13_ARGS, "--json", "--no-plot")
    assert r.exit_code == 1
    ch = checks(r)
    assert [k for k, c in ch.items() if c["status"] == "FAIL"] == ["mask_ps"]
    assert ch["mask"]["status"] == "PASS" and ch["power"]["status"] == "PASS"
    assert ch["power"]["label"] == "ERP" and ch["power"]["limit"] == 44.77  # mobile: 30 W
    assert ch["power"]["review"] is True
    assert ch["mask_ps"]["limit"] == -35


def test_same_trace_as_portable_and_fixed(tmp_path: Path) -> None:
    args = [*B13_ARGS, "--json", "--no-plot"]
    i = args.index("mobile")
    portable = checks(analyze(tmp_path, B13, *args[:i], "portable", *args[i + 1 :]))
    fixed = checks(analyze(tmp_path, B13, *args[:i], "fixed", *args[i + 1 :]))
    assert portable["power"]["limit"] == 34.77 and portable["power"]["status"] == "PASS"
    assert fixed["power"]["status"] == "N/A" and "fixed and base station" in fixed["power"]["note"]
    assert fixed["mask_ps"]["limit"] == -46 and fixed["mask_ps"]["status"] == "FAIL"


def test_papr_na_without_input(tmp_path: Path) -> None:
    r = analyze(tmp_path, B66, *B66_ARGS[:-2], "--no-plot")
    assert r.exit_code == 0
    assert "Overall: PASS (not evaluated: PAPR)" in r.output


def test_run_folder_plot_and_log_columns(tmp_path: Path) -> None:
    r = analyze(tmp_path, B13, *B13_ARGS, "--dut", "TCU-1")
    assert r.exit_code == 1
    (d,) = [p for p in (tmp_path / "out").iterdir() if p.is_dir()]
    png = (d / f"{d.name}_plot.png").read_bytes()
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 10_000
    with open(tmp_path / "out" / "runs_log.csv", newline="", encoding="utf-8") as fh:
        (row,) = list(csv.DictReader(fh))
    assert (row["tech"], row["band"], row["device_class"], row["bw_mhz"]) == (
        "lte",
        "B13",
        "mobile",
        "10.0",
    )
    assert (row["channel_low_MHz"], row["channel_high_MHz"], row["papr_db"]) == (
        "777.0",
        "787.0",
        "",
    )
    assert row["failed_checks"] == "Public-safety mask" and row["method"] == ""
    run = json.loads((d / f"{d.name}_run.json").read_text(encoding="utf-8"))
    assert run["settings"]["band"] == "B13" and run["settings"]["deviceClass"] == "mobile"


def test_offset_from_uses_the_channel_centre(tmp_path: Path) -> None:
    vna = tmp_path / "vna.csv"
    vna.write_text("freq_MHz,S21_dB\n1700,-10\n1760,-13\n")
    r = analyze(tmp_path, B66, *B66_ARGS, "--offset-from", str(vna), "--json", "--no-plot")
    s = json.loads(r.output)["settings"]
    assert s["offsetAtMHz"] == 1730.0 and s["offsetDb"] == pytest.approx(11.5)


def test_short_span_mask_is_na(tmp_path: Path) -> None:
    lines = B66.read_text(encoding="utf-8").splitlines()
    head, rows = lines[:4], lines[4:]
    keep = [r for r in rows if 1718.5 <= float(r.split(",")[0]) <= 1741.5]
    short = tmp_path / "short.csv"
    short.write_text("\n".join(head + keep) + "\n", encoding="utf-8")
    r = analyze(tmp_path, short, *B66_ARGS, "--no-plot")
    assert r.exit_code == 0
    assert "Overall: PASS (not evaluated: Emission mask (-13 dBm))" in r.output
    assert "Widen the span to 1718.000–1742.000 MHz" in r.output


@pytest.mark.parametrize(
    ("args", "msg"),
    [
        ([*B66_ARGS[:2], *B66_ARGS[4:]], "--tech lte needs --band"),
        ([*B66_ARGS[:4], *B66_ARGS[6:]], "--tech lte needs --device"),
        ([*B66_ARGS[:6], *B66_ARGS[8:]], "--tech lte needs --bw"),
        ([*B66_ARGS[:8], *B66_ARGS[10:]], "exactly one of --channel-low or --center"),
        ([*B66_ARGS, "--center", "1730"], "exactly one of --channel-low or --center"),
        ([*B13_ARGS[:7], "20", *B13_ARGS[8:]], "--bw must be one of [5, 10] MHz for B13"),
        ([*B66_ARGS, "--class", "eud"], "--class only apply to --tech cbrs"),
        ([*B66_ARGS, "--ndb", "20"], "--ndb only apply to --tech halow"),
        (
            ["--tech", "cbrs", "--class", "eud", "--antenna-gain", "2", "--band", "B66"],
            "--band only apply to --tech lte",
        ),
        (
            ["--tech", "halow", "--antenna-gain", "6", "--device", "fixed"],
            "only apply to --tech lte",
        ),
        (
            ["--tech", "halow", "--antenna-gain", "6", "--bw", "10"],
            "--bw only apply to --tech cbrs, unii, lte",
        ),
    ],
)
def test_bad_option_combinations_exit_2(tmp_path: Path, args: list[str], msg: str) -> None:
    r = analyze(tmp_path, B66, *args)
    assert r.exit_code == 2 and msg in r.output, r.output


def test_unknown_band_or_device_is_rejected(tmp_path: Path) -> None:
    assert analyze(tmp_path, B66, *B66_ARGS[:3], "B7", *B66_ARGS[4:]).exit_code == 2
    assert analyze(tmp_path, B66, *B66_ARGS[:5], "handheld", *B66_ARGS[6:]).exit_code == 2


def test_antenna_gain_is_required(tmp_path: Path) -> None:
    r = analyze(tmp_path, B66, *B66_ARGS[:10], *B66_ARGS[12:])
    plain = re.sub(r"\x1b\[[0-9;]*m", "", r.output)  # Typer/rich may colour usage errors
    assert r.exit_code == 2 and "--antenna-gain" in plain
