"""Command-line interface for rfcomp."""

from __future__ import annotations

import datetime as dt
import json
import math
from dataclasses import asdict, replace
from enum import StrEnum
from pathlib import Path
from typing import Annotated, NoReturn

import typer

from rfcomp import __version__
from rfcomp.coloc import radiolist
from rfcomp.core import vna
from rfcomp.core.measure import n_db_bandwidth
from rfcomp.core.result import Result
from rfcomp.core.trace import parse_rbw_hz, parse_trace
from rfcomp.limits import load as load_limits
from rfcomp.reports import run_outputs as ro
from rfcomp.reports.console import as_json, table
from rfcomp.reports.run_outputs import RunMeta, git_commit, sha256_file
from rfcomp.techs import REVIEW_SECTION, cbrs, halow, lte, unii, wifi24

app = typer.Typer(help="RF compliance analysis toolkit.", no_args_is_help=True)
log_app = typer.Typer(help="Runs log (runs_log.csv) in the results root.", no_args_is_help=True)
app.add_typer(log_app, name="log")

OUT_HELP = f"Results root: one folder per run plus runs_log.csv (default {ro.DEFAULT_ROOT})."


class Tech(StrEnum):
    halow = "halow"
    cbrs = "cbrs"
    wifi24 = "wifi24"
    unii = "unii"
    lte = "lte"


class DeviceClass(StrEnum):
    eud = "eud"
    catA = "catA"
    catB = "catB"
    client = "client"
    apIndoor = "apIndoor"
    apOutdoor = "apOutdoor"


CBRS_CLASSES = (DeviceClass.eud, DeviceClass.catA, DeviceClass.catB)
UNII_CLASSES = (DeviceClass.client, DeviceClass.apIndoor, DeviceClass.apOutdoor)
# technology-specific options: anything else given with a tech is an error
TECH_OPTIONS = {
    Tech.halow: ("--ndb", "--method"),
    Tech.cbrs: ("--class", "--bw", "--channel-low", "--papr"),
    Tech.wifi24: ("--method", "--channel", "--detector", "--average-trace", "--peak-trace"),
    Tech.unii: (
        "--class",
        "--bw",
        "--channel",
        "--eirp-above-30deg",
        "--detector",
        "--average-trace",
        "--peak-trace",
    ),
    Tech.lte: (
        "--band",
        "--device",
        "--bw",
        "--channel-low",
        "--papr",
        "--gnss-trace",
        "--gnss-antenna-gain",
        "--gnss-offset",
    ),
}
_LIMITS = load_limits()
LteBand = StrEnum("LteBand", {k: k for k in _LIMITS.fcc["lte"]["bands"]})
LteDevice = StrEnum("LteDevice", {c: c for c in _LIMITS.lte_device_class.classes})


class Method(StrEnum):
    peak = "peak"
    average = "average"


def _fail(msg: str) -> NoReturn:
    """Report bad input on stderr and exit 2."""
    typer.echo(f"Error: {msg}", err=True)
    raise typer.Exit(2)


@app.callback()
def main() -> None:
    """RF compliance analysis toolkit."""


@app.command()
def version() -> None:
    """Print the rfcomp version."""
    typer.echo(__version__)


@app.command()
def analyze(
    trace: Annotated[
        Path,
        typer.Argument(
            help="Analyzer trace export (frequency, dBm per RBW).",
            exists=True,
            dir_okay=False,
            readable=True,
        ),
    ],
    tech: Annotated[Tech, typer.Option(help="Technology to evaluate.")],
    antenna_gain: Annotated[
        float, typer.Option("--antenna-gain", help="Antenna gain of the product, dBi (required).")
    ],
    center: Annotated[
        float | None,
        typer.Option(
            help="Channel centre, MHz. HaLow and Wi-Fi 2.4 GHz: nominal, reported only. CBRS, "
            "LTE: sets the channel with --bw (or use --channel-low). Not for U-NII "
            "(use --channel)."
        ),
    ] = None,
    ndb: Annotated[
        int | None,
        typer.Option(
            help="HaLow: extra n-dB bandwidth to report: 6, 20 or 26 (default 6). The DTS "
            "check is 6 dB."
        ),
    ] = None,
    method: Annotated[
        Method | None,
        typer.Option(help="HaLow / Wi-Fi 2.4 GHz band-edge method: peak (default) or average."),
    ] = None,
    device_class: Annotated[
        DeviceClass | None,
        typer.Option(
            "--class",
            help="Device class (required). CBRS: eud, catA or catB. U-NII: client, apIndoor or "
            "apOutdoor.",
        ),
    ] = None,
    bw: Annotated[
        float | None,
        typer.Option(
            help="Channel bandwidth, MHz. CBRS: 5, 10, 15 or 20. U-NII: 20, 40, 80 or 160. "
            "LTE: one the band lists."
        ),
    ] = None,
    band: Annotated[
        LteBand | None,
        typer.Option(help="LTE band (uplink), required for lte: " + ", ".join(LteBand) + "."),
    ] = None,
    device: Annotated[
        LteDevice | None,
        typer.Option(
            help="LTE device type, required for lte: " + ", ".join(LteDevice) + ". Sets the "
            "power limit where the rule differs by station type."
        ),
    ] = None,
    channel: Annotated[
        int | None,
        typer.Option(
            help="Wi-Fi channel number. U-NII: required, with --bw (sets the sub-band). "
            "2.4 GHz: optional (nominal centre, reported)."
        ),
    ] = None,
    eirp_above_30deg: Annotated[
        float | None,
        typer.Option(
            "--eirp-above-30deg",
            help="U-NII-1 outdoor AP: measured maximum EIRP at elevations above 30°, dBm "
            "(judged; N/A if not given).",
        ),
    ] = None,
    channel_low: Annotated[
        float | None,
        typer.Option(help="CBRS, LTE lower channel edge, MHz (or give --center)."),
    ] = None,
    papr: Annotated[
        float | None,
        typer.Option(
            help="CBRS, LTE measured PAPR at 0.1 % CCDF, dB (judged for CBSDs and LTE Bands 2, "
            "4, 66; N/A there when not given)."
        ),
    ] = None,
    detector: Annotated[
        Method | None,
        typer.Option(
            help="Wi-Fi (wifi24, unii): detector of the main trace, average (default) or peak. "
            "Restricted bands are judged against both §15.35(b) limits: the §15.209 average "
            "(−41.23 dBm/MHz EIRP) and the peak (−21.23 dBm/MHz EIRP). The limit for the other "
            "detector needs --average-trace or --peak-trace, else it is N/A (a peak trace within "
            "the average limit passes it)."
        ),
    ] = None,
    average_trace: Annotated[
        Path | None,
        typer.Option(
            help="Wi-Fi, with --detector peak: average-detector trace of the same sweep, for the "
            "restricted-band average limit. RBW from its header, else --rbw; same offset.",
            exists=True,
            dir_okay=False,
            readable=True,
        ),
    ] = None,
    peak_trace: Annotated[
        Path | None,
        typer.Option(
            help="Wi-Fi, with --detector average (default): peak-detector trace of the same "
            "sweep, for the restricted-band peak limit. RBW from its header, else --rbw; same "
            "offset.",
            exists=True,
            dir_okay=False,
            readable=True,
        ),
    ] = None,
    gnss_trace: Annotated[
        Path | None,
        typer.Option(
            help="LTE Band 13: second trace covering 1559–1610 MHz for the §27.53(f) GNSS checks "
            "(else they use the main trace, and are N/A unless it covers the range). Its RBW "
            "comes from its header, else --rbw.",
            exists=True,
            dir_okay=False,
            readable=True,
        ),
    ] = None,
    gnss_antenna_gain: Annotated[
        float | None,
        typer.Option(
            help="LTE Band 13: antenna gain in 1559–1610 MHz, dBi (GNSS checks are N/A without it)."
        ),
    ] = None,
    gnss_offset: Annotated[
        float | None,
        typer.Option(
            help="LTE Band 13: reference offset for the GNSS trace, dB (default: the VNA sweep "
            "at 1584.5 MHz with --offset-from, else --offset)."
        ),
    ] = None,
    rbw: Annotated[
        float | None,
        typer.Option(
            help="RBW the trace was taken with, kHz. Required unless the file header states it; "
            "must agree with the file when both are given."
        ),
    ] = None,
    offset: Annotated[
        float | None,
        typer.Option(help="Reference offset added to the trace (cable/attenuator), dB."),
    ] = None,
    offset_from: Annotated[
        Path | None,
        typer.Option(
            help="VNA sweep CSV (freq_MHz,S11_dB,S21_dB,S12_dB,S22_dB): offset = −S21 at "
            "--center, else at the measured 6 dB centre. Not with --offset.",
            exists=True,
            dir_okay=False,
            readable=True,
        ),
    ] = None,
    offset_col: Annotated[
        str | None,
        typer.Option(help=f"VNA column to use with --offset-from (default {vna.DEFAULT_COL})."),
    ] = None,
    units: Annotated[
        str, typer.Option(help="Frequency units: auto, or a multiplier to Hz (1, 1e3, 1e6, 1e9).")
    ] = "auto",
    json_out: Annotated[bool, typer.Option("--json", help="Print the result as JSON.")] = False,
    out: Annotated[Path | None, typer.Option(help=OUT_HELP)] = None,
    out_dir_name: Annotated[
        str | None,
        typer.Option(
            help="Run folder name instead of <YYYYMMDD-HHMMSS>_<tech>_<file-stem>_<run_id>; "
            "must not exist yet."
        ),
    ] = None,
    operator: Annotated[
        str | None,
        typer.Option(help="Who ran the measurement (default $RFCOMP_OPERATOR, else OS user)."),
    ] = None,
    dut: Annotated[str, typer.Option(help="Device under test (runs log, plot title).")] = "",
    notes: Annotated[str, typer.Option(help="Free-text notes (runs log).")] = "",
    no_plot: Annotated[bool, typer.Option("--no-plot", help="Skip the plot PNG.")] = False,
) -> None:
    """Analyze a trace. Exit code 0 = PASS, 1 = FAIL, 2 = bad input."""
    given = {
        "--ndb": ndb,
        "--method": method,
        "--class": device_class,
        "--bw": bw,
        "--channel-low": channel_low,
        "--papr": papr,
        "--channel": channel,
        "--eirp-above-30deg": eirp_above_30deg,
        "--band": band,
        "--device": device,
        "--detector": detector,
        "--average-trace": average_trace,
        "--peak-trace": peak_trace,
        "--gnss-trace": gnss_trace,
        "--gnss-antenna-gain": gnss_antenna_gain,
        "--gnss-offset": gnss_offset,
    }
    stray = [k for k, v in given.items() if v is not None and k not in TECH_OPTIONS[tech]]
    if stray:
        _fail(
            " ".join(
                f"{k} only apply to --tech "
                f"{', '.join(t.value for t in Tech if k in TECH_OPTIONS[t])}."
                for k in stray
            )
        )
    channel_lo = channel_hi = None
    lte_cfg0: lte.LteConfig | None = None
    sub_band = ""
    nominal_c: float | None = None  # Wi-Fi channel centre
    if tech in (Tech.halow, Tech.wifi24):
        method = method or Method.peak
    if tech in (Tech.wifi24, Tech.unii):
        detector = detector or Method.average
        if average_trace is not None and detector == Method.average:
            _fail("--average-trace needs --detector peak (the main trace is the average trace).")
        if peak_trace is not None and detector == Method.peak:
            _fail("--peak-trace needs --detector average (the main trace is the peak trace).")
    if tech == Tech.halow:
        ndb = 6 if ndb is None else ndb
        if ndb not in (6, 20, 26):
            raise typer.BadParameter("must be 6, 20 or 26", param_hint="--ndb")
    elif tech == Tech.wifi24:
        plan = load_limits().fcc["wifi24"]["channelsUS"]
        if channel is not None:
            if center is not None:
                _fail("give --channel or --center for --tech wifi24, not both.")
            if not 1 <= channel <= 13:
                _fail("--channel for wifi24 must be 1–13.")
            nominal_c = plan["f1MHz"] + plan["stepMHz"] * (channel - 1)
    elif tech == Tech.unii:
        if device_class is None or bw is None or channel is None:
            _fail("--tech unii needs --class, --bw and --channel.")
        if device_class not in UNII_CLASSES:
            _fail("--class for unii must be client, apIndoor or apOutdoor.")
        if center is not None:
            _fail("--center does not apply to --tech unii; give --channel and --bw.")
        widths = load_limits().function("uniiChecks")["channelPlan"]["widthsMHz"]
        if bw not in widths:
            _fail(f"--bw for unii must be one of {widths} MHz.")
        try:
            sub_band, nominal_c, channel_lo, channel_hi = unii.channel_geometry(channel, int(bw))
        except ValueError as e:
            _fail(str(e))
        if eirp_above_30deg is not None and not (
            sub_band == "U-NII-1" and device_class == DeviceClass.apOutdoor
        ):
            _fail("--eirp-above-30deg only applies to a U-NII-1 apOutdoor (§15.407(a)(1)(i)).")
    elif tech == Tech.lte:
        missing = [k for k in ("--band", "--device", "--bw") if given[k] is None]
        if missing:
            _fail(f"--tech lte needs {', '.join(missing)}.")
        if (channel_low is None) == (center is None):
            _fail("--tech lte needs exactly one of --channel-low or --center.")
        assert band is not None and device is not None and bw is not None
        bws = _LIMITS.fcc["lte"]["bands"][band.value]["bwsMHz"]
        if bw not in bws:
            _fail(f"--bw must be one of {bws} MHz for {band.value}.")
        gnss_given = [
            k
            for k in ("--gnss-trace", "--gnss-antenna-gain", "--gnss-offset")
            if given[k] is not None
        ]
        if gnss_given and not lte.gnss_applies(band.value):
            _fail(f"{', '.join(gnss_given)} only apply to Band 13 (§27.53(f)).")
        if gnss_trace is not None and gnss_antenna_gain is None:
            _fail("--gnss-trace needs --gnss-antenna-gain (antenna gain in 1559–1610 MHz).")
        if gnss_offset is not None and gnss_trace is None:
            _fail("--gnss-offset needs --gnss-trace.")
        lte_cfg0 = lte.LteConfig(
            band=band.value,
            bw_mhz=bw,
            device_class=device.value,
            antenna_gain_dbi=antenna_gain,
            low_mhz=channel_low,
            center_mhz=center if channel_low is None else None,
            papr_db=papr,
            gnss_antenna_gain_dbi=gnss_antenna_gain,
        )
        channel_lo, channel_hi = lte_cfg0.edges()
    else:
        if device_class is None or bw is None:
            _fail("--tech cbrs needs --class and --bw.")
        if device_class not in CBRS_CLASSES:
            _fail("--class for cbrs must be eud, catA or catB.")
        if (channel_low is None) == (center is None):
            _fail("--tech cbrs needs exactly one of --channel-low or --center.")
        try:
            cbrs_cfg0 = cbrs.CbrsConfig(
                device_class=device_class.value,
                bw_mhz=bw,
                antenna_gain_dbi=antenna_gain,
                low_mhz=channel_low,
                center_mhz=center if channel_low is None else None,
                papr_db=papr,
            )
        except ValueError as e:
            _fail(str(e))
        if bw not in load_limits().fcc["cbrs"]["bwsMHz"]:
            _fail(f"--bw must be one of {load_limits().fcc['cbrs']['bwsMHz']} MHz.")
        channel_lo, channel_hi = cbrs_cfg0.edges()
    if offset is not None and offset_from is not None:
        _fail("use either --offset or --offset-from, not both.")
    if offset_col is not None and offset_from is None:
        _fail("--offset-col needs --offset-from.")
    text = trace.read_text(encoding="utf-8", errors="replace")
    try:
        t = parse_trace(text, units, 0.0)
        file_rbw_hz = parse_rbw_hz(text)
    except ValueError as e:
        _fail(f"{trace}: {e}")
    offset_at_mhz: float | None = None
    offset_sha = ""
    sweep: vna.VnaSweep | None = None
    if offset_from is not None:
        try:
            sweep = vna.load_sweep(offset_from, offset_col or vna.DEFAULT_COL)
            if tech in (Tech.cbrs, Tech.unii, Tech.lte):
                offset_at_mhz = (channel_lo + channel_hi) / 2  # type: ignore[operator]
            elif center is not None:
                offset_at_mhz = center
            elif nominal_c is not None:
                offset_at_mhz = nominal_c
            else:  # measured 6 dB centre; the offset shifts levels only, so measure before it
                m = n_db_bandwidth(t.f, t.a, load_limits().dts_bandwidth.nDb)
                offset_at_mhz = (m.f_l + m.f_r) / 2
            offset_db = sweep.offset_db(offset_at_mhz)
        except vna.VnaError as e:
            _fail(str(e))
        offset_source = "vna"
        offset_sha = sha256_file(offset_from)
    elif offset is not None:
        offset_db, offset_source = offset, "flag"
    else:
        offset_db, offset_source = 0.0, "none"
    if offset_db != 0.0:
        t = parse_trace(text, units, offset_db)
    if file_rbw_hz is None and rbw is None:
        _fail(f"{trace}: the file does not state an RBW; pass --rbw <kHz>.")
    if (
        file_rbw_hz is not None
        and rbw is not None
        and not math.isclose(file_rbw_hz, rbw * 1e3, rel_tol=1e-9)
    ):
        _fail(
            f"{trace}: RBW mismatch: the file states {file_rbw_hz / 1e3:g} kHz "
            f"but --rbw is {rbw:g} kHz."
        )
    rbw_hz = file_rbw_hz if file_rbw_hz is not None else float(rbw or 0) * 1e3
    rbw_source = "file" if file_rbw_hz is not None else "flag"
    rbw_from = "file" if rbw_source == "file" else "--rbw"
    gnss_t = None
    gnss_info: dict = {}
    if gnss_trace is not None:
        g_text = gnss_trace.read_text(encoding="utf-8", errors="replace")
        g_fn = load_limits().function("lteGnss")
        g_at = (g_fn["loMHz"] + g_fn["hiMHz"]) / 2
        if gnss_offset is not None:
            g_off, g_src = gnss_offset, "flag"
        elif sweep is not None:
            try:
                g_off, g_src = sweep.offset_db(g_at), "vna"
            except vna.VnaError as e:
                _fail(f"{e}; pass --gnss-offset for the GNSS trace.")
        else:
            g_off, g_src = offset_db, offset_source
        try:
            gnss_t = parse_trace(g_text, units, g_off)
            g_rbw_file = parse_rbw_hz(g_text)
        except ValueError as e:
            _fail(f"{gnss_trace}: {e}")
        if g_rbw_file is None and rbw is None:
            _fail(f"{gnss_trace}: the file does not state an RBW; pass --rbw <kHz>.")
        g_rbw = g_rbw_file if g_rbw_file is not None else float(rbw or 0) * 1e3
        gnss_info = {
            "gnssTrace": str(gnss_trace),
            "gnssTraceSha256": sha256_file(gnss_trace),
            "gnssPoints": int(len(gnss_t.f)),
            "gnssSpanMHz": [float(gnss_t.f[0]), float(gnss_t.f[-1])],
            "gnssRbwKHz": g_rbw / 1e3,
            "gnssRbwSource": "file" if g_rbw_file is not None else "flag",
            "gnssOffsetDb": g_off,
            "gnssOffsetSource": g_src,
            "gnssOffsetAtMHz": g_at if g_src == "vna" else None,
        }
    second_path = average_trace or peak_trace
    second_t = None
    second_info: dict = {}
    if second_path is not None:
        s_det = "average" if average_trace is not None else "peak"
        s_text = second_path.read_text(encoding="utf-8", errors="replace")
        try:
            second_t = parse_trace(s_text, units, offset_db)
            s_rbw_file = parse_rbw_hz(s_text)
        except ValueError as e:
            _fail(f"{second_path}: {e}")
        if s_rbw_file is None and rbw is None:
            _fail(f"{second_path}: the file does not state an RBW; pass --rbw <kHz>.")
        s_rbw = s_rbw_file if s_rbw_file is not None else float(rbw or 0) * 1e3
        second_t = replace(second_t, rbw=s_rbw)
        second_info = {
            "secondTrace": str(second_path),
            "secondTraceDetector": s_det,
            "secondTraceSha256": sha256_file(second_path),
            "secondPoints": int(len(second_t.f)),
            "secondSpanMHz": [float(second_t.f[0]), float(second_t.f[-1])],
            "secondRbwKHz": s_rbw / 1e3,
            "secondRbwSource": "file" if s_rbw_file is not None else "flag",
        }
    pair = {
        "average_trace": second_t if average_trace is not None else None,
        "peak_trace": second_t if peak_trace is not None else None,
    }
    measured_c: float | None = None
    if tech == Tech.halow:
        cfg = halow.HalowConfig(
            antenna_gain_dbi=antenna_gain,
            ndb=ndb,
            band_edge_method=method.value,
            rbw_hz=rbw_hz,
        )
        result = halow.evaluate(t, cfg)
        bwd = result.check("bandwidth").detail
        measured_c = (float(bwd["m1MHz"]) + float(bwd["m2MHz"])) / 2
    elif tech == Tech.wifi24:
        result = wifi24.evaluate(
            t,
            wifi24.Wifi24Config(
                antenna_gain_dbi=antenna_gain,
                band_edge_method=method.value,
                detector=detector.value,  # type: ignore[union-attr]
                rbw_hz=rbw_hz,
            ),
            **pair,
        )
        bwd = result.check("bandwidth").detail
        measured_c = (float(bwd["m1MHz"]) + float(bwd["m2MHz"])) / 2
    elif tech == Tech.unii:
        result = unii.evaluate(
            t,
            unii.UniiConfig(
                antenna_gain_dbi=antenna_gain,
                device_class=device_class.value,
                channel=channel,
                width_mhz=int(bw),
                eirp_above_30deg_dbm=eirp_above_30deg,
                detector=detector.value,  # type: ignore[union-attr]
                rbw_hz=rbw_hz,
            ),
            **pair,
        )
    elif tech == Tech.lte:
        assert lte_cfg0 is not None
        upd: dict = {"rbw_hz": rbw_hz}
        if gnss_t is not None:
            upd["gnss_rbw_hz"] = gnss_info["gnssRbwKHz"] * 1e3
        result = lte.evaluate(t, lte_cfg0.model_copy(update=upd), gnss_trace=gnss_t)
    else:
        result = cbrs.evaluate(t, cbrs_cfg0.model_copy(update={"rbw_hz": rbw_hz}))
    settings = {
        "trace": str(trace),
        "points": int(len(t.f)),
        "spanMHz": [float(t.f[0]), float(t.f[-1])],
        "rbwKHz": rbw_hz / 1e3,
        "rbwSource": rbw_source,
        "offsetDb": offset_db,
        "offsetSource": offset_source,
        "offsetFile": str(offset_from) if offset_from else None,
        "offsetColumn": (offset_col or vna.DEFAULT_COL) if offset_from else None,
        "offsetAtMHz": offset_at_mhz,
        "antennaGainDbi": antenna_gain,
        "centerMHz": center,
    }
    if tech == Tech.halow:
        settings.update(ndb=ndb, bandEdgeMethod=method.value, measuredCenterMHz=measured_c)
    elif tech == Tech.wifi24:
        settings.update(
            bandEdgeMethod=method.value,
            detector=detector.value,  # type: ignore[union-attr]
            channel=channel,
            channelCenterMHz=nominal_c,
            measuredCenterMHz=measured_c,
            **second_info,
        )
    elif tech == Tech.unii:
        settings.update(
            deviceClass=device_class.value,
            bwMHz=bw,
            channel=channel,
            subBand=sub_band,
            channelCenterMHz=nominal_c,
            channelLowMHz=channel_lo,
            channelHighMHz=channel_hi,
            eirpAbove30degDbm=eirp_above_30deg,
            detector=detector.value,  # type: ignore[union-attr]
            **second_info,
        )
    elif tech == Tech.lte:
        settings.update(
            band=band.value,  # type: ignore[union-attr]
            deviceClass=device.value,  # type: ignore[union-attr]
            bwMHz=bw,
            channelLowMHz=channel_lo,
            channelHighMHz=channel_hi,
            paprDb=papr,
            gnssAntennaGainDbi=gnss_antenna_gain,
            **gnss_info,
        )
    else:
        settings.update(
            deviceClass=device_class.value,
            bwMHz=bw,
            channelLowMHz=channel_lo,
            channelHighMHz=channel_hi,
            paprDb=papr,
        )
    now = ro.now_local()
    if out_dir_name is not None and (
        not out_dir_name.strip()
        or Path(out_dir_name).name != out_dir_name
        or out_dir_name.startswith(".")
    ):
        _fail(f"--out-dir-name must be a plain folder name, got {out_dir_name!r}.")
    try:
        root = ro.resolve_root(out)
    except OSError as e:
        _fail(f"cannot create results root: {e}")
    failed = [c.label for c in result.checks if c.passed is False]
    meta = RunMeta(
        run_name="",
        run_id="",
        timestamp_local=now.isoformat(timespec="seconds"),
        timestamp_utc=now.astimezone(dt.UTC).isoformat(timespec="seconds"),
        operator=operator if operator is not None else ro.default_operator(),
        dut=dut,
        center_MHz=center,
        notes=notes,
        tech=tech.value,
        input_file=str(trace),
        input_sha256=sha256_file(trace),
        points=int(len(t.f)),
        span_start_MHz=float(t.f[0]),
        span_stop_MHz=float(t.f[-1]),
        rbw_kHz=rbw_hz / 1e3,
        rbw_source=rbw_source,
        offset_dB=offset_db,
        offset_source=offset_source,
        offset_file=str(offset_from) if offset_from else "",
        offset_file_sha256=offset_sha,
        antenna_gain_dBi=antenna_gain,
        method=method.value if tech in (Tech.halow, Tech.wifi24) else "",
        device_class=(
            device_class.value  # type: ignore[union-attr]
            if tech in (Tech.cbrs, Tech.unii)
            else device.value  # type: ignore[union-attr]
            if tech == Tech.lte
            else ""
        ),
        band=band.value if band is not None else "",
        bw_mhz=bw if tech in (Tech.cbrs, Tech.unii, Tech.lte) else None,
        channel_low_MHz=channel_lo,
        channel_high_MHz=channel_hi,
        papr_db=papr,
        channel=channel,
        sub_band=sub_band,
        eirp_above_30deg_dBm=eirp_above_30deg,
        verdict=result.verdict,
        n_fail=len(failed),
        rfcomp_version=__version__,
        git_commit=git_commit(),
        limits_version=load_limits().version,
        failed_checks="; ".join(failed),
        results_folder="",
        detector=(
            detector.value  # type: ignore[union-attr]
            if tech in (Tech.wifi24, Tech.unii)
            else ""
        ),
        second_trace_file=str(second_path) if second_path else "",
        second_trace_sha256=second_info.get("secondTraceSha256", ""),
        gnss_trace_file=str(gnss_trace) if gnss_trace else "",
        gnss_trace_sha256=gnss_info.get("gnssTraceSha256", ""),
        gnss_antenna_gain_dBi=gnss_antenna_gain,
    )
    try:
        run_dir, meta = ro.write_run(
            root,
            meta,
            result,
            t.f,
            t.a,
            settings,
            now=now,
            stem=trace.stem,
            name=out_dir_name,
            plot=not no_plot,
        )
    except FileExistsError as e:
        _fail(f"{e}; choose another --out-dir-name (existing runs are never overwritten).")
    try:
        ro.rebuild_log(root)
    except Exception as e:  # noqa: BLE001 - the run itself is complete
        typer.echo(f"Warning: runs log not rebuilt ({e}); run `rfcomp log rebuild`.", err=True)

    if json_out:
        doc = as_json(
            result, {"run": {**asdict(meta), "outputDir": str(run_dir)}, "settings": settings}
        )
        typer.echo(json.dumps(doc, indent=2, ensure_ascii=False))
    else:
        offset_text = f"offset {offset_db:g} dB"
        if offset_from is not None:
            offset_text = (
                f"offset {offset_db:.2f} dB (from {offset_from} at {offset_at_mhz:.3f} MHz)"
            )
        span = (
            f"{len(t.f)} points, {t.f[0]:.4f}–{t.f[-1]:.4f} MHz, "
            f"RBW {rbw_hz / 1e3:g} kHz (from {rbw_from}), {offset_text}, "
            f"antenna {antenna_gain:g} dBi"
        )
        header = [f"rfcomp {__version__} · {tech.value} · {trace.name}"]
        meta_l = load_limits().section_meta(REVIEW_SECTION[tech])
        if meta_l.review:
            header.append(
                f"In RF review: {meta_l.title} limits await RF engineer sign-off "
                "(pre-compliance use only)."
            )
        if tech in (Tech.halow, Tech.wifi24):
            line = f"{span}, band edge {method.value} method"
            if tech == Tech.wifi24:
                line += f", {detector.value} detector"  # type: ignore[union-attr]
            header.append(line)
            c_line = f"Measured 6 dB centre {measured_c:.4f} MHz"
            if center is not None:
                c_line += f" ({(measured_c - center) * 1e3:+.1f} kHz from --center {center:g} MHz)"
            elif nominal_c is not None:
                c_line += (
                    f" ({(measured_c - nominal_c) * 1e3:+.1f} kHz from channel {channel}, "
                    f"{nominal_c:g} MHz)"
                )
            header.append(c_line)
        elif tech == Tech.unii:
            cls = unii.limit_class(sub_band, device_class.value)
            label = load_limits().fcc["unii"]["subbands"][sub_band]["classes"][cls]["label"]
            header += [
                f"{span}, {detector.value} detector",  # type: ignore[union-attr]
                f"{sub_band} channel {channel} ({bw:g} MHz, {channel_lo:g}–{channel_hi:g} MHz), "
                f"{device_class.value} (limits: {label.lower()})",
            ]
        elif tech == Tech.lte:
            b = _LIMITS.fcc["lte"]["bands"][band.value]  # type: ignore[union-attr]
            header += [
                span,
                f"{band.value} {b['name']} (uplink {b['ulLoMHz']:g}–{b['ulHiMHz']:g} MHz), "  # type: ignore[union-attr]
                f"{device.value} station, {bw:g} MHz channel "  # type: ignore[union-attr]
                f"{channel_lo:.3f}–{channel_hi:.3f} MHz"
                + (f", PAPR {papr:g} dB" if papr is not None else ""),
            ]
            if gnss_t is not None:
                header.append(
                    f"GNSS trace {gnss_trace.name}: {len(gnss_t.f)} points, "  # type: ignore[union-attr]
                    f"{gnss_t.f[0]:.4f}–{gnss_t.f[-1]:.4f} MHz, "
                    f"RBW {gnss_info['gnssRbwKHz']:g} kHz, "
                    f"offset {gnss_info['gnssOffsetDb']:.2f} dB ({gnss_info['gnssOffsetSource']}), "
                    f"antenna {gnss_antenna_gain:g} dBi"
                )
            elif gnss_antenna_gain is not None:
                header.append(f"GNSS from the main trace, antenna {gnss_antenna_gain:g} dBi")
        else:
            label = load_limits().fcc["cbrs"]["classes"][device_class.value]["label"]
            header += [
                span,
                f"{label}, {bw:g} MHz channel {channel_lo:.3f}–{channel_hi:.3f} MHz"
                + (f", PAPR {papr:g} dB" if papr is not None else ""),
            ]
        if second_t is not None:
            header.append(
                f"{second_info['secondTraceDetector'].capitalize()}-detector trace "
                f"{second_path.name}: {len(second_t.f)} points, "  # type: ignore[union-attr]
                f"{second_t.f[0]:.4f}–{second_t.f[-1]:.4f} MHz, "
                f"RBW {second_info['secondRbwKHz']:g} kHz, restricted bands only"
            )
        header.append("")
        typer.echo(table(result, header))
        typer.echo(f"\nResults: {run_dir}")
    raise typer.Exit(0 if result.passed else 1)


class ReportFormat(StrEnum):
    html = "html"
    pdf = "pdf"
    both = "both"


def _parse_date(name: str, value: str | None) -> dt.date | None:
    if value is None:
        return None
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        _fail(f"{name} must be YYYY-MM-DD, got {value!r}.")


@app.command()
def report(
    dut: Annotated[
        str, typer.Option(help="Device under test: the --dut name its runs were made with.")
    ],
    since: Annotated[
        str | None, typer.Option(help="First run date to include, YYYY-MM-DD (local date).")
    ] = None,
    until: Annotated[
        str | None, typer.Option(help="Last run date to include, YYYY-MM-DD (local date).")
    ] = None,
    run: Annotated[
        list[str] | None,
        typer.Option(help="Include only this run (folder name); repeat for several."),
    ] = None,
    latest_only: Annotated[
        bool,
        typer.Option(
            "--latest-only", help="Keep only the newest run per tech, band/channel and class."
        ),
    ] = False,
    fmt: Annotated[
        ReportFormat,
        typer.Option("--format", help="html, pdf (needs the 'pdf' extra) or both."),
    ] = ReportFormat.html,
    out: Annotated[Path | None, typer.Option(help=OUT_HELP)] = None,
    title: Annotated[str | None, typer.Option(help="Report title.")] = None,
    prepared_by: Annotated[
        str | None,
        typer.Option(help="Name on the cover (default $RFCOMP_OPERATOR, else the OS user)."),
    ] = None,
) -> None:
    """One self-contained report for a device from runs already in the results root.

    Writes <out>/reports/<YYYYMMDD-HHMMSS>_<dut>_<id>/ with the HTML (plots embedded), the PDF if
    asked, and a manifest of the included runs. Exit code 0 = no FAIL, 1 = a check FAILs,
    2 = bad input.
    """
    from rfcomp.reports import device_report as dr

    sel = dr.Selection(
        dut=dut,
        since=_parse_date("--since", since),
        until=_parse_date("--until", until),
        runs=tuple(run or ()),
        latest_only=latest_only,
    )
    if fmt != ReportFormat.html and not dr.pdf_available():
        _fail(dr.PDF_MISSING)
    root = Path(out if out is not None else ro.DEFAULT_ROOT).expanduser()
    if not root.is_dir():
        _fail(f"results root {root} does not exist.")
    now = ro.now_local()
    try:
        entries = dr.select_runs(root, sel)
        rep = dr.build(
            entries,
            sel,
            title=title or f"Pre-compliance report: {dut}",
            prepared_by=prepared_by if prepared_by is not None else ro.default_operator(),
            generated=now,
        )
    except dr.ReportError as e:
        _fail(str(e))
    folder, name = dr.write_report(root, rep, sel, fmt_=fmt.value, now=now)
    c = rep.counts
    n = len(entries)
    typer.echo(f"rfcomp {__version__} · report · {dut}: {n} run{'s' if n != 1 else ''}")
    typer.echo(
        f"Overall: {rep.verdict} ({c['FAIL']} FAIL, {c['N/A']} N/A, {c['MEASURE']} MEASURE, "
        f"{c['review']} RF review)"
    )
    for f in sorted(folder.iterdir()):
        typer.echo(f"  {f.name}")
    typer.echo(f"\nReport: {folder}")
    raise typer.Exit(1 if rep.any_fail else 0)


@log_app.command("rebuild")
def log_rebuild(out: Annotated[Path | None, typer.Option(help=OUT_HELP)] = None) -> None:
    """Rebuild runs_log.csv from the run folders (newest first)."""
    root = Path(out if out is not None else ro.DEFAULT_ROOT).expanduser()
    if not root.is_dir():
        _fail(f"results root {root} does not exist.")
    try:
        path, n, skipped = ro.rebuild_log(root)
    except OSError as e:
        typer.echo(f"Error: could not rebuild the runs log: {e}", err=True)
        raise typer.Exit(1) from e
    for note in skipped:
        typer.echo(f"Skipped {note}", err=True)
    typer.echo(f"Rebuilt {path}: {n} run{'s' if n != 1 else ''}")


# ------------------------------------------------------------------------------------- coloc
coloc_app = typer.Typer(
    help="Co-location (several radios in one product): intermod, RF exposure, test plan. "
    "Takes a radio list (YAML or CSV), not a trace.",
    no_args_is_help=True,
)
app.add_typer(coloc_app, name="coloc")

RadioFile = Annotated[
    Path,
    typer.Argument(
        help="Radio list, YAML or CSV (columns: tech, band, freq_mhz, bw_mhz, pwr_dbm, gain_dbi, "
        "duty_pct, separation_cm, ...; see examples/coloc/).",
        exists=True,
        dir_okay=False,
        readable=True,
    ),
]
OutOpt = Annotated[Path | None, typer.Option(help=OUT_HELP)]
OutNameOpt = Annotated[
    str | None,
    typer.Option(
        help="Run folder name instead of <YYYYMMDD-HHMMSS>_coloc-<cmd>_<file-stem>_<run_id>; "
        "must not exist yet."
    ),
]
OperatorOpt = Annotated[
    str | None, typer.Option(help="Who ran the analysis (default $RFCOMP_OPERATOR, else OS user).")
]
DutOpt = Annotated[str, typer.Option(help="Product name (runs log, plot title).")]
NotesOpt = Annotated[str, typer.Option(help="Free-text notes (runs log).")]
JsonOpt = Annotated[bool, typer.Option("--json", help="Print the result as JSON.")]
NoPlotOpt = Annotated[bool, typer.Option("--no-plot", help="Skip the plot PNG.")]


class Use(StrEnum):
    mobile = "mobile"
    portable = "portable"


UseOpt = Annotated[
    Use | None,
    typer.Option(
        help="How people use the product (required here or as `use:` in a YAML file): mobile "
        "(≥ 20 cm, MPE) or portable (< 20 cm, SAR exemption / measured SAR)."
    ),
]
SepOpt = Annotated[
    float | None,
    typer.Option(
        "--separation-cm",
        help="Distance from the antennas to people, cm, ≥ 0.5 (required here or as "
        "separation_cm in the file).",
    ),
]


def _merge(name: str, cli: object, file: object) -> object:
    """A product value from the command line or the file; both given must agree."""
    if cli is not None and file is not None and cli != file:
        _fail(f"{name} is {file} in the radio list but {cli} on the command line.")
    return cli if cli is not None else file


def _load_radios(path: Path, need: radiolist.Need) -> radiolist.RadioList:
    try:
        rl = radiolist.load_file(path)
        radiolist.require(rl, need)
    except radiolist.RadioListError as e:
        _fail(str(e))
    except OSError as e:
        _fail(f"{path}: {e}")
    return rl


def _radio_rows(rl: radiolist.RadioList) -> tuple[list[str], list[dict[str, object]]]:
    """The radio list as used, in the input CSV format (it loads back with `rfcomp coloc`)."""
    cols = list(radiolist.ROW_KEYS)
    rows: list[dict[str, object]] = []
    for r in rl.rows:
        d: dict[str, object] = {k: getattr(r, k) for k in cols if hasattr(r, k)}
        d["separation_cm"], d["antenna_spacing_cm"] = rl.separation_cm, rl.antenna_spacing_cm
        if r.receive_only:
            d["tx"] = None
            d["whole_band"] = None
        rows.append(d)
    return cols, rows


def _coloc_run(
    *,
    cmd: str,
    rl: radiolist.RadioList,
    path: Path,
    result: Result,
    settings: dict[str, object],
    tables: ro.Tables,
    plotter: ro.Plotter,
    header: list[str],
    use: str = "",
    separation: float | None = None,
    spacing: float | None = None,
    out: Path | None,
    out_dir_name: str | None,
    operator: str | None,
    dut: str,
    notes: str,
    json_out: bool,
    no_plot: bool,
) -> NoReturn:
    tech = f"coloc-{cmd}"
    now = ro.now_local()
    if out_dir_name is not None and (
        not out_dir_name.strip()
        or Path(out_dir_name).name != out_dir_name
        or out_dir_name.startswith(".")
    ):
        _fail(f"--out-dir-name must be a plain folder name, got {out_dir_name!r}.")
    try:
        root = ro.resolve_root(out)
    except OSError as e:
        _fail(f"cannot create results root: {e}")
    failed = [c.label for c in result.checks if c.passed is False]
    meta = RunMeta(
        run_name="",
        run_id="",
        timestamp_local=now.isoformat(timespec="seconds"),
        timestamp_utc=now.astimezone(dt.UTC).isoformat(timespec="seconds"),
        operator=operator if operator is not None else ro.default_operator(),
        dut=dut,
        center_MHz=None,
        notes=notes,
        tech=tech,
        input_file=str(path),
        input_sha256=sha256_file(path),
        points=None,
        span_start_MHz=None,
        span_stop_MHz=None,
        rbw_kHz=None,
        rbw_source="",
        offset_dB=None,
        offset_source="",
        offset_file="",
        offset_file_sha256="",
        antenna_gain_dBi=None,
        method="",
        device_class="",
        band="",
        bw_mhz=None,
        channel_low_MHz=None,
        channel_high_MHz=None,
        papr_db=None,
        channel=None,
        sub_band="",
        eirp_above_30deg_dBm=None,
        verdict=result.verdict,
        n_fail=len(failed),
        rfcomp_version=__version__,
        git_commit=git_commit(),
        limits_version=load_limits().version,
        failed_checks="; ".join(failed),
        results_folder="",
        radios=len(rl.rows),
        use_condition=use,
        separation_cm=separation,
        antenna_spacing_cm=spacing,
        n_measure=sum(1 for c in result.checks if c.measure),
    )
    tables = {"radios_used": _radio_rows(rl), **tables}
    try:
        run_dir, meta = ro.write_run(
            root,
            meta,
            result,
            None,
            None,
            settings,
            now=now,
            stem=path.stem,
            name=out_dir_name,
            plot=not no_plot,
            tables=tables,
            plotter=plotter,
        )
    except FileExistsError as e:
        _fail(f"{e}; choose another --out-dir-name (existing runs are never overwritten).")
    try:
        ro.rebuild_log(root)
    except Exception as e:  # noqa: BLE001 - the run itself is complete
        typer.echo(f"Warning: runs log not rebuilt ({e}); run `rfcomp log rebuild`.", err=True)
    if json_out:
        doc = as_json(
            result, {"run": {**asdict(meta), "outputDir": str(run_dir)}, "settings": settings}
        )
        typer.echo(json.dumps(doc, indent=2, ensure_ascii=False))
    else:
        top = [f"rfcomp {__version__} · {tech} · {path.name}"]
        top.append(
            "In RF review: the co-location tools and the RF exposure limits await RF engineer "
            "sign-off (pre-compliance use only)."
        )
        typer.echo(table(result, [*top, *header, ""]))
        typer.echo(f"\nResults: {run_dir}")
    raise typer.Exit(0 if result.passed else 1)


def _plot_title(meta: RunMeta, what: str) -> tuple[str, str]:
    title = f"{what} · {Path(meta.input_file).name}" + (f" · {meta.dut}" if meta.dut else "")
    footer = (
        f"{meta.run_name} · {meta.timestamp_local} · rfcomp {meta.rfcomp_version} "
        f"({meta.git_commit}) · limits {meta.limits_version} · input {meta.input_file}"
    )
    return title, footer


@coloc_app.command("im")
def coloc_im(
    radios_file: RadioFile,
    harmonics: Annotated[
        int,
        typer.Option(
            min=2,
            max=10,
            help="Highest harmonic, 2–10 (default 10, the §15.33(a) / §2.1057(a) search range).",
        ),
    ] = 10,
    im5: Annotated[bool, typer.Option("--im5", help="Include 5th-order IM products.")] = False,
    out: OutOpt = None,
    out_dir_name: OutNameOpt = None,
    operator: OperatorOpt = None,
    dut: DutOpt = "",
    notes: NotesOpt = "",
    json_out: JsonOpt = False,
    no_plot: NoPlotOpt = False,
) -> None:
    """Harmonics and intermod products vs §15.205 restricted bands and the host's receivers.

    A product with a Part 15 source in a restricted band is MEASURE: its level must be verified
    against §15.209 by a radiated test. Exit code 0 = PASS (MEASURE items included), 1 = FAIL (a
    channel outside its band), 2 = bad input.
    """
    from rfcomp.coloc import im as coloc_im_mod

    rl = _load_radios(radios_file, "im")
    run = coloc_im_mod.evaluate(rl.radios(), coloc_im_mod.ImConfig(harmonics, im5))
    rows = run.rows()
    cols = list(rows[0]) if rows else ["product"]

    def plotter(png: Path, meta: RunMeta) -> None:
        from rfcomp.reports.plot_coloc import plot_im

        title, footer = _plot_title(meta, "Co-location intermod")
        plot_im(png, run, title=title, footer=footer)

    n_r = sum(1 for c in run.result.checks if c.measure)
    settings = {
        "radioList": str(radios_file),
        "harmonics": harmonics,
        "im5": im5,
        "products": len(run.products),
        "toMeasure": n_r,
    }
    header = [
        f"{len(rl.rows)} radios, {sum(1 for r in rl.rows if r.tx)} transmitting; harmonics to "
        f"{harmonics}, IM to {'5th' if im5 else '3rd'} order: {len(run.products)} products, "
        f"{n_r} to measure (Part 15 source in a §15.205 restricted band)",
    ]
    l1 = coloc_im_mod.gnss_l1_hits(run.products)
    if l1:
        settings["gnssL1Hits"] = [p.label for p in l1]
        header.append(
            f"GNSS desense risk: {len(l1)} product{'s' if len(l1) != 1 else ''} on GNSS L1 "
            f"({'; '.join(p.label for p in l1)}). Check GNSS sensitivity with these radios on."
        )
    _coloc_run(
        cmd="im",
        rl=rl,
        path=radios_file,
        result=run.result,
        settings=settings,
        tables={"products": (cols, rows)},
        plotter=plotter,
        header=header,
        out=out,
        out_dir_name=out_dir_name,
        operator=operator,
        dut=dut,
        notes=notes,
        json_out=json_out,
        no_plot=no_plot,
    )


@coloc_app.command("mpe")
def coloc_mpe(
    radios_file: RadioFile,
    use: UseOpt = None,
    separation_cm: SepOpt = None,
    out: OutOpt = None,
    out_dir_name: OutNameOpt = None,
    operator: OperatorOpt = None,
    dut: DutOpt = "",
    notes: NotesOpt = "",
    json_out: JsonOpt = False,
    no_plot: NoPlotOpt = False,
) -> None:
    """Simultaneous-transmission RF exposure: per-radio ratios and their sum (≤ 1).

    Exit code 0 = PASS, 1 = FAIL, 2 = bad input.
    """
    from rfcomp.coloc import mpe as coloc_mpe_mod

    rl = _load_radios(radios_file, "mpe")
    mode = _merge("use", use.value if use else None, rl.use)
    d = _merge("separation_cm", separation_cm, rl.separation_cm)
    if mode is None or d is None:
        _fail("coloc mpe needs --use and --separation-cm (or use / separation_cm in the file).")
    min_d = load_limits().sar_exemption.dMinCm
    if float(d) < min_d:  # type: ignore[arg-type]
        _fail(f"--separation-cm must be at least {min_d:g} cm.")
    cfg = coloc_mpe_mod.MpeConfig(mode=mode, separation_cm=float(d))  # type: ignore[arg-type]
    run = coloc_mpe_mod.evaluate(rl.radios(), cfg)
    rows = run.rows()
    cols = list(rows[0]) if rows else ["radio"]

    def plotter(png: Path, meta: RunMeta) -> None:
        from rfcomp.reports.plot_coloc import plot_mpe

        title, footer = _plot_title(meta, "Co-location RF exposure")
        plot_mpe(png, run, title=title, footer=footer)

    settings = {
        "radioList": str(radios_file),
        "use": mode,
        "separationCm": float(d),
        "minDistanceCm": run.min_distance_cm,
    }
    s = next(c for c in run.result.checks if c.detail.get("key") == "exposure_sum")
    header = [
        f"{len(rl.rows)} radios, {mode} use at {float(d):g} cm"
        + (f": {s.detail['result']}" if "result" in s.detail else "")
        + (f"; minimum MPE separation {run.min_distance_cm:.2f} cm" if run.min_distance_cm else ""),
    ]
    _coloc_run(
        cmd="mpe",
        rl=rl,
        path=radios_file,
        result=run.result,
        settings=settings,
        tables={"exposure": (cols, rows)},
        plotter=plotter,
        header=header,
        use=str(mode),
        separation=float(d),
        out=out,
        out_dir_name=out_dir_name,
        operator=operator,
        dut=dut,
        notes=notes,
        json_out=json_out,
        no_plot=no_plot,
    )


@coloc_app.command("plan")
def coloc_plan(
    radios_file: RadioFile,
    use: UseOpt = None,
    separation_cm: SepOpt = None,
    antenna_spacing_cm: Annotated[
        float | None,
        typer.Option(
            "--antenna-spacing-cm",
            help="Distance between the radios' antennas, cm (required here or as "
            "antenna_spacing_cm in the file). Closer than 20 cm = co-located (KDB 447498).",
        ),
    ] = None,
    mains: Annotated[
        bool | None,
        typer.Option(
            "--mains/--no-mains",
            help="Powered from the AC mains (required here or as `mains:` in a YAML file).",
        ),
    ] = None,
    out: OutOpt = None,
    out_dir_name: OutNameOpt = None,
    operator: OperatorOpt = None,
    dut: DutOpt = "",
    notes: NotesOpt = "",
    json_out: JsonOpt = False,
    no_plot: NoPlotOpt = False,
) -> None:
    """Certification path per radio and the lab test matrix (every channel of each band).

    Exit code 0 = PASS (every module rides on its grant, exposure sum ≤ 1), 1 = FAIL, 2 = bad input.
    """
    from rfcomp.coloc import plan as coloc_plan_mod

    rl = _load_radios(radios_file, "plan")
    mode = _merge("use", use.value if use else None, rl.use)
    d = _merge("separation_cm", separation_cm, rl.separation_cm)
    sp = _merge("antenna_spacing_cm", antenna_spacing_cm, rl.antenna_spacing_cm)
    m = _merge("mains", mains, rl.mains)
    missing = [
        k
        for k, v in (
            ("--use", mode),
            ("--separation-cm", d),
            ("--antenna-spacing-cm", sp),
            ("--mains/--no-mains", m),
        )
        if v is None
    ]
    if missing:
        _fail(f"coloc plan needs {', '.join(missing)} (or the same values in the file).")
    min_d = load_limits().sar_exemption.dMinCm
    if float(d) < min_d:  # type: ignore[arg-type]
        _fail(f"--separation-cm must be at least {min_d:g} cm.")
    if float(sp) < 0:  # type: ignore[arg-type]
        _fail("--antenna-spacing-cm must be ≥ 0.")
    cfg = coloc_plan_mod.PlanConfig(
        use=mode,  # type: ignore[arg-type]
        separation_cm=float(d),  # type: ignore[arg-type]
        antenna_spacing_cm=float(sp),  # type: ignore[arg-type]
        mains=bool(m),
        product=dut or rl.product or "",
    )
    run = coloc_plan_mod.evaluate(rl.radios(), cfg)
    p = run.plan
    path_rows: list[dict[str, object]] = [
        {"radio": x.n, "path": x.label, "why": " ".join(x.why)} for x in p.paths
    ]
    matrix: list[dict[str, object]] = [
        {
            "#": k + 1,
            "test": r.test,
            "applies_to": r.applies,
            "configuration": r.config,
            "rule": r.rule,
            "why": r.why,
            "who": r.who,
            "freq_MHz": r.freq_mhz or None,
            "radios_on": r.radios_on or None,
            "limit": r.limit or None,
        }
        for k, r in enumerate(p.rows)
    ]

    def plotter(png: Path, meta: RunMeta) -> None:
        from rfcomp.reports.plot_coloc import plot_plan

        title, footer = _plot_title(meta, "Co-location test plan")
        plot_plan(png, run, title=title, footer=footer)

    settings = {
        "radioList": str(radios_file),
        "use": mode,
        "separationCm": float(d),  # type: ignore[arg-type]
        "antennaSpacingCm": float(sp),
        "mains": bool(m),
        "colocated": p.coloc,  # type: ignore[arg-type]
        "product": cfg.product,
    }
    chg = [x.n for x in p.paths if x.kind != "ok"]
    header = [
        f"{cfg.product + ': ' if cfg.product else ''}{len(p.paths)} radios, {mode} use at "
        f"{float(d):g} cm, antennas {float(sp):g} cm apart"  # type: ignore[arg-type]
        f"{' (co-located)' if p.coloc else ''}, {'mains' if m else 'not mains'} powered",
        f"Certification work: {len(chg)} of {len(p.paths)}"
        + (f" ({', '.join(chg)})" if chg else " (all radios ride on their module grants)")
        + f"; {len(p.rows)} test-matrix rows",
        *(f"  {x.n}: {x.label}. {' '.join(x.why)}" for x in p.paths),
    ]
    _coloc_run(
        cmd="plan",
        rl=rl,
        path=radios_file,
        result=run.result,
        settings=settings,
        tables={
            "paths": (["radio", "path", "why"], path_rows),
            "plan": (
                [
                    "#",
                    "test",
                    "applies_to",
                    "configuration",
                    "rule",
                    "why",
                    "who",
                    "freq_MHz",
                    "radios_on",
                    "limit",
                ],
                matrix,
            ),
        },
        plotter=plotter,
        header=header,
        use=str(mode),
        separation=float(d),  # type: ignore[arg-type]
        spacing=float(sp),
        out=out,
        out_dir_name=out_dir_name,
        operator=operator,
        dut=dut,  # type: ignore[arg-type]
        notes=notes,
        json_out=json_out,
        no_plot=no_plot,
    )


if __name__ == "__main__":
    app()
