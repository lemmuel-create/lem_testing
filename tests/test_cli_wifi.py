"""`rfcomp analyze --tech wifi24 / unii` (examples/wifi24, examples/unii; tmp dirs only)."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from rfcomp.cli import app

EX = Path(__file__).parents[1] / "examples"
W24_PASS = EX / "wifi24" / "wifi24_ch6_ofdm20_17dbm_pass.csv"
W24_FAIL = EX / "wifi24" / "wifi24_ch11_ofdm20_22dbm_fail.csv"
U_PASS = EX / "unii" / "unii2c_ch100_18dbm_pass.csv"
U_FAIL = EX / "unii" / "unii2a_ch64_23dbm_fail.csv"
W24 = ["--tech", "wifi24", "--antenna-gain", "2"]
U2C = ["--tech", "unii", "--class", "apIndoor", "--bw", "20", "--channel", "100"]
U2A = ["--tech", "unii", "--class", "client", "--bw", "20", "--channel", "64"]
runner = CliRunner()


def analyze(tmp_path: Path, trace: Path, *args: str, plot: bool = False):
    extra = [] if plot else ["--no-plot"]
    return runner.invoke(
        app, ["analyze", str(trace), *args, "--out", str(tmp_path / "out"), *extra]
    )


def checks(r) -> dict:
    return {c["detail"]["key"]: c for c in json.loads(r.output)["checks"]}


# --- wifi24 ---------------------------------------------------------------------------------------
def test_wifi24_pass(tmp_path: Path) -> None:
    r = analyze(tmp_path, W24_PASS, *W24, "--channel", "6")
    assert r.exit_code == 0, r.output
    assert "In RF review: Wi-Fi 2.4 GHz (§15.247)" in r.output
    assert "from channel 6, 2437 MHz" in r.output
    assert "Restricted 2310–2390 (EIRP, average)" in r.output and "-41.23 dBm/MHz" in r.output
    # the peak restricted-band limit needs a peak-detector trace
    assert (
        "Overall: PASS (not evaluated: Restricted 2483.5–2500 (EIRP, peak), "
        "Restricted 2310–2390 (EIRP, peak))" in r.output
    )


def test_wifi24_fail_restricted_above(tmp_path: Path) -> None:
    r = analyze(tmp_path, W24_FAIL, *W24, "--json")
    assert r.exit_code == 1, r.output
    c = checks(r)
    assert c["restricted_high"]["status"] == "FAIL"
    assert c["restricted_high"]["margin"] == pytest.approx(-5.24, abs=0.005)
    assert c["restricted_high"]["cite"] == "47 CFR §15.205(a), §15.209(a)"
    assert c["band_edge_high"]["status"] == "PASS"
    s = json.loads(r.output)["settings"]
    assert s["bandEdgeMethod"] == "peak" and s["channel"] is None


def test_wifi24_gain_lowers_limits(tmp_path: Path) -> None:
    r = analyze(tmp_path, W24_PASS, "--tech", "wifi24", "--antenna-gain", "9", "--json")
    c = checks(r)
    assert c["power"]["limit"] == 27 and c["psd"]["limit"] == 5
    assert "§15.247(b)(4)" in c["power"]["cite"]


def test_wifi24_average_method(tmp_path: Path) -> None:
    r = analyze(tmp_path, W24_PASS, *W24, "--method", "average", "--json")
    assert checks(r)["band_edge_low"]["limit"] == 30


# --- unii -----------------------------------------------------------------------------------------
def test_unii_pass_names_what_was_not_evaluated(tmp_path: Path) -> None:
    r = analyze(tmp_path, U_PASS, *U2C, "--antenna-gain", "3")
    assert r.exit_code == 0, r.output
    assert "In RF review: Wi-Fi 5 GHz U-NII (§15.407)" in r.output
    assert "U-NII-2C channel 100 (20 MHz, 5490–5510 MHz), apIndoor" in r.output
    assert "5490.000–5510.000 MHz" in r.output  # channel containment row shows the edges
    assert (
        "Overall: PASS (not evaluated: Restricted 4500–5150 (EIRP, average), "
        "Restricted 4500–5150 (EIRP, peak), Restricted 5350–5460 (EIRP, peak))" in r.output
    )
    assert "Widen the span to cover 4500–5150 MHz." in r.output


def test_unii_fail_psd_and_restricted(tmp_path: Path) -> None:
    r = analyze(tmp_path, U_FAIL, *U2A, "--antenna-gain", "3", "--json")
    assert r.exit_code == 1, r.output
    c = checks(r)
    assert c["psd"]["status"] == "FAIL" and c["restricted_5350_5460"]["status"] == "FAIL"
    assert c["tpc"]["status"] == "INFO" and c["dfs"]["value"] == -64
    s = json.loads(r.output)["settings"]
    assert s["subBand"] == "U-NII-2A" and s["channelLowMHz"] == 5310


def test_unii_outdoor_ap_elevation_input(tmp_path: Path) -> None:
    args = ["--tech", "unii", "--class", "apOutdoor", "--bw", "20", "--channel", "36"]
    trace = EX / "unii" / "unii2c_ch100_18dbm_pass.csv"  # any trace: the input is judged as given
    c = checks(analyze(tmp_path, trace, *args, "--antenna-gain", "3", "--json"))
    assert c["elevation_eirp"]["status"] == "N/A"
    r = analyze(tmp_path, trace, *args, "--antenna-gain", "3", "--eirp-above-30deg", "21.01")
    assert "EIRP above 30°" in r.output
    c = checks(
        analyze(
            tmp_path, trace, *args, "--antenna-gain", "3", "--eirp-above-30deg", "21.01", "--json"
        )
    )
    assert c["elevation_eirp"]["status"] == "FAIL" and c["elevation_eirp"]["review"] is True


@pytest.mark.parametrize(
    ("args", "msg"),
    [
        (
            ["--tech", "unii", "--class", "client", "--bw", "20"],
            "needs --class, --bw and --channel",
        ),
        ([*U2C[:-1], "144"], "straddles U-NII-2C and U-NII-3"),
        (["--tech", "unii", "--class", "client", "--bw", "20", "--channel", "169"], "U-NII-4"),
        (
            ["--tech", "unii", "--class", "eud", "--bw", "20", "--channel", "100"],
            "client, apIndoor",
        ),
        ([*U2C[:5], "30", *U2C[6:]], "--bw for unii must be one of"),
        ([*U2C, "--center", "5500"], "--center does not apply to --tech unii"),
        ([*U2C, "--eirp-above-30deg", "20"], "only applies to a U-NII-1 apOutdoor"),
        ([*U2C, "--method", "peak"], "--method only apply to --tech halow, wifi24"),
        (["--tech", "wifi24", "--class", "client"], "--class only apply to --tech cbrs, unii"),
        (["--tech", "wifi24", "--channel", "14"], "--channel for wifi24 must be 1–13"),
        (["--tech", "wifi24", "--channel", "6", "--center", "2437"], "not both"),
        (["--tech", "cbrs", "--class", "client", "--bw", "10", "--center", "3625"], "eud, catA"),
    ],
)
def test_bad_options_exit_2(tmp_path: Path, args: list[str], msg: str) -> None:
    r = analyze(tmp_path, U_PASS, *args, "--antenna-gain", "3")
    assert r.exit_code == 2 and msg in r.output, r.output


# --- outputs --------------------------------------------------------------------------------------
def test_run_folder_plot_and_log_columns(tmp_path: Path) -> None:
    r = analyze(tmp_path, U_FAIL, *U2A, "--antenna-gain", "3", plot=True)
    assert r.exit_code == 1, r.output
    r = analyze(tmp_path, W24_PASS, *W24, "--channel", "6", plot=True)
    assert r.exit_code == 0, r.output
    root = tmp_path / "out"
    runs = sorted(d for d in root.iterdir() if d.is_dir())
    assert len(runs) == 2
    for d in runs:
        assert (d / f"{d.name}_plot.png").stat().st_size > 10_000
    rows = list(csv.DictReader((root / "runs_log.csv").open(encoding="utf-8")))
    by_tech = {row["tech"]: row for row in rows}
    u, w = by_tech["unii"], by_tech["wifi24"]
    assert (u["channel"], u["sub_band"], u["device_class"], u["bw_mhz"]) == (
        "64",
        "U-NII-2A",
        "client",
        "20.0",
    )
    assert (u["channel_low_MHz"], u["channel_high_MHz"], u["method"]) == ("5310.0", "5330.0", "")
    assert u["verdict"] == "FAIL" and "Peak PSD" in u["failed_checks"]
    assert (w["channel"], w["method"], w["sub_band"], w["device_class"]) == ("6", "peak", "", "")
    assert w["verdict"] == "PASS"


# --- detectors: both §15.35(b) limits on the restricted bands ------------------------------------
def scaled(tmp_path: Path, src: Path, name: str, lo: float, hi: float, delta: float) -> Path:
    """Copy of an example trace with `delta` dB added to every point in [lo, hi] MHz."""
    out = []
    for line in src.read_text(encoding="utf-8").splitlines():
        parts = line.split(",")
        try:
            f, a = float(parts[0]), float(parts[1])
        except (ValueError, IndexError):
            out.append(line)
            continue
        out.append(f"{parts[0]},{a + delta if lo <= f <= hi else a!r}")
    p = tmp_path / name
    p.write_text("\n".join(out) + "\n", encoding="utf-8")
    return p


def test_wifi24_detector_default_average_in_header_and_log(tmp_path: Path) -> None:
    r = analyze(tmp_path, W24_PASS, *W24)
    assert r.exit_code == 0, r.output
    assert "band edge peak method, average detector" in r.output
    (row,) = csv.DictReader((tmp_path / "out" / "runs_log.csv").open(encoding="utf-8"))
    assert row["detector"] == "average" and row["second_trace_file"] == ""


def test_wifi24_peak_trace_over_average_limit_is_never_a_plain_pass(tmp_path: Path) -> None:
    """ch11 example: −35.98 dBm/MHz in 2483.5–2500. Passes the peak limit (−21.23); the average
    limit (−41.23) cannot be judged from a peak trace that exceeds it."""
    r = analyze(tmp_path, W24_FAIL, *W24, "--detector", "peak", "--json")
    c = checks(r)
    pk, avg = c["restricted_high_peak"], c["restricted_high"]
    assert pk["status"] == "PASS" and pk["limit"] == pytest.approx(-21.23, abs=0.005)
    assert pk["margin"] == pytest.approx(14.76, abs=0.005)
    assert pk["cite"] == "47 CFR §15.205(a), §15.209(a), §15.35(b)"
    assert avg["status"] == "N/A" and "--average-trace FILE" in avg["note"]
    assert c["restricted_low"]["status"] == "PASS"  # −67 dBm/MHz peak bounds the average
    assert c["restricted_low"]["detail"]["source"] == "peak-bound"
    doc = json.loads(r.output)
    assert doc["settings"]["detector"] == "peak" and doc["run"]["detector"] == "peak"
    r = analyze(tmp_path, W24_FAIL, *W24, "--detector", "peak")
    assert "peak detector" in r.output and "average detector" not in r.output
    assert "Overall: PASS (not evaluated: Restricted 2483.5–2500 (EIRP, average))" in r.output
    assert "\nOverall: PASS\n" not in r.output


def test_wifi24_peak_and_average_traces_in_one_run(tmp_path: Path) -> None:
    # average trace 3 dB under the peak trace in 2483.5–2500: −38.98 dBm/MHz, still over −41.23
    avg = scaled(tmp_path, W24_FAIL, "avg.csv", 2483.5, 2500, -3.0)
    args = [*W24, "--detector", "peak", "--average-trace", str(avg)]
    r = analyze(tmp_path, W24_FAIL, *args, "--json")
    assert r.exit_code == 1
    c = checks(r)
    assert c["restricted_high"]["status"] == "FAIL"
    assert c["restricted_high"]["value"] == pytest.approx(-38.98, abs=0.005)
    assert c["restricted_high"]["detail"]["source"] == "average-trace"
    assert c["restricted_high_peak"]["status"] == "PASS"
    s = json.loads(r.output)["settings"]
    assert s["secondTrace"] == str(avg) and s["secondTraceDetector"] == "average"
    r = analyze(tmp_path, W24_FAIL, *args)
    assert "Average-detector trace avg.csv: 4201 points" in r.output
    rows = list(csv.DictReader((tmp_path / "out" / "runs_log.csv").open(encoding="utf-8")))
    assert rows[0]["second_trace_file"] == str(avg) and len(rows[0]["second_trace_sha256"]) == 64
    # and the other way round: average main trace, peak trace 20 dB higher
    pk = scaled(tmp_path, W24_PASS, "pk.csv", 2483.5, 2500, 45.0)
    c = checks(analyze(tmp_path, W24_PASS, *W24, "--peak-trace", str(pk), "--json"))
    assert c["restricted_high_peak"]["status"] == "FAIL"
    assert c["restricted_high_peak"]["detail"]["source"] == "peak-trace"
    assert c["restricted_high"]["status"] == "PASS"


def test_unii_peak_detector(tmp_path: Path) -> None:
    c = checks(
        analyze(tmp_path, U_FAIL, *U2A, "--antenna-gain", "3", "--detector", "peak", "--json")
    )
    # 5350–5460: −39.51 dBm/MHz on a peak trace: over the average limit → N/A; under the peak
    assert c["restricted_5350_5460"]["status"] == "N/A"
    assert c["restricted_5350_5460_peak"]["status"] == "PASS"
    assert c["restricted_5350_5460_peak"]["cite"].endswith("§15.35(b); §15.407(b)(10)")


@pytest.mark.parametrize(
    ("trace", "args", "msg"),
    [
        (W24_PASS, ["--average-trace", str(W24_PASS)], "--average-trace needs --detector peak"),
        (
            W24_PASS,
            ["--detector", "peak", "--peak-trace", str(W24_PASS)],
            "--peak-trace needs --detector average",
        ),
    ],
)
def test_second_trace_must_be_the_other_detector(
    tmp_path: Path, trace: Path, args: list[str], msg: str
) -> None:
    r = analyze(tmp_path, trace, *W24, *args)
    assert r.exit_code == 2 and msg in r.output, r.output


def test_detector_only_for_wifi(tmp_path: Path) -> None:
    r = analyze(tmp_path, W24_PASS, "--tech", "halow", "--antenna-gain", "3", "--detector", "peak")
    assert r.exit_code == 2 and "--detector only apply to --tech wifi24, unii" in r.output
