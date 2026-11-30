"""`analyze`: validate the options, evaluate a trace, write the run folder and the runs log."""

from __future__ import annotations

import datetime as dt
import math
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from rfcomp import __version__
from rfcomp.api.errors import InputError
from rfcomp.api.models import (
    CBRS_CLASSES,
    TECH_OPTIONS,
    UNII_CLASSES,
    AnalyzeInput,
    DeviceClass,
    Method,
    RunOptions,
    Tech,
    flag,
)
from rfcomp.api.runs import check_out_dir_name, record_path, resolve_root, write_and_log
from rfcomp.core import vna
from rfcomp.core.measure import n_db_bandwidth
from rfcomp.core.result import Result
from rfcomp.core.trace import parse_rbw_hz, parse_trace
from rfcomp.limits import load as load_limits
from rfcomp.reports import run_outputs as ro
from rfcomp.reports.console import as_json
from rfcomp.reports.run_outputs import RunMeta, git_commit, sha256_file
from rfcomp.techs import REVIEW_SECTION, cbrs, halow, lte, unii, wifi24


@dataclass
class RunOutcome:
    """A completed run: the result, its folder and recorded metadata, plus console text."""

    result: Result
    run_dir: Path
    meta: RunMeta
    settings: dict[str, Any]
    header: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def as_json(self) -> dict[str, Any]:
        return as_json(
            self.result,
            {
                "run": {**asdict(self.meta), "outputDir": str(self.run_dir)},
                "settings": self.settings,
            },
        )


def _fail(msg: str) -> Any:
    raise InputError(msg)


def analyze(inp: AnalyzeInput, opts: RunOptions) -> RunOutcome:
    """Run `rfcomp analyze`. Raises InputError on bad input (nothing is written then)."""
    trace = inp.trace
    tech = inp.tech
    antenna_gain = inp.antenna_gain
    center = inp.center
    ndb = inp.ndb
    method = inp.method
    device_class = inp.device_class
    bw = inp.bw
    band = inp.band
    device = inp.device
    channel = inp.channel
    eirp_above_30deg = inp.eirp_above_30deg
    channel_low = inp.channel_low
    papr = inp.papr
    detector = inp.detector
    average_trace = inp.average_trace
    peak_trace = inp.peak_trace
    gnss_trace = inp.gnss_trace
    gnss_antenna_gain = inp.gnss_antenna_gain
    gnss_offset = inp.gnss_offset
    rbw = inp.rbw
    offset = inp.offset
    offset_from = inp.offset_from
    offset_col = inp.offset_col
    units = inp.units
    limits = load_limits()

    given = {
        flag(AnalyzeInput, n): getattr(inp, n)
        for n in (
            "ndb",
            "method",
            "device_class",
            "bw",
            "channel_low",
            "papr",
            "channel",
            "eirp_above_30deg",
            "band",
            "device",
            "detector",
            "average_trace",
            "peak_trace",
            "gnss_trace",
            "gnss_antenna_gain",
            "gnss_offset",
        )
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
            raise InputError("must be 6, 20 or 26", param_hint="--ndb")
    elif tech == Tech.wifi24:
        plan = limits.fcc["wifi24"]["channelsUS"]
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
        widths = limits.function("uniiChecks")["channelPlan"]["widthsMHz"]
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
        bws = limits.fcc["lte"]["bands"][band.value]["bwsMHz"]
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
        if bw not in limits.fcc["cbrs"]["bwsMHz"]:
            _fail(f"--bw must be one of {limits.fcc['cbrs']['bwsMHz']} MHz.")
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
                m = n_db_bandwidth(t.f, t.a, limits.dts_bandwidth.nDb)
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
    rec = record_path(opts)
    gnss_t = None
    gnss_info: dict = {}
    if gnss_trace is not None:
        g_text = gnss_trace.read_text(encoding="utf-8", errors="replace")
        g_fn = limits.function("lteGnss")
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
            "gnssTrace": rec(gnss_trace),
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
            "secondTrace": rec(second_path),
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
    check_out_dir_name(opts.out_dir_name)  # before the analysis, as a bad name writes nothing
    measured_c: float | None = None
    if tech == Tech.halow:
        cfg = halow.HalowConfig(
            antenna_gain_dbi=antenna_gain,
            ndb=ndb,
            band_edge_method=method.value,  # type: ignore[union-attr]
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
                band_edge_method=method.value,  # type: ignore[union-attr]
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
                device_class=device_class.value,  # type: ignore[union-attr]
                channel=channel,
                width_mhz=int(bw),  # type: ignore[arg-type]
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
    settings: dict[str, Any] = {
        "trace": rec(trace),
        "points": int(len(t.f)),
        "spanMHz": [float(t.f[0]), float(t.f[-1])],
        "rbwKHz": rbw_hz / 1e3,
        "rbwSource": rbw_source,
        "offsetDb": offset_db,
        "offsetSource": offset_source,
        "offsetFile": rec(offset_from) if offset_from else None,
        "offsetColumn": (offset_col or vna.DEFAULT_COL) if offset_from else None,
        "offsetAtMHz": offset_at_mhz,
        "antennaGainDbi": antenna_gain,
        "centerMHz": center,
    }
    if tech == Tech.halow:
        settings.update(ndb=ndb, bandEdgeMethod=method.value, measuredCenterMHz=measured_c)  # type: ignore[union-attr]
    elif tech == Tech.wifi24:
        settings.update(
            bandEdgeMethod=method.value,  # type: ignore[union-attr]
            detector=detector.value,  # type: ignore[union-attr]
            channel=channel,
            channelCenterMHz=nominal_c,
            measuredCenterMHz=measured_c,
            **second_info,
        )
    elif tech == Tech.unii:
        settings.update(
            deviceClass=device_class.value,  # type: ignore[union-attr]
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
            deviceClass=device_class.value,  # type: ignore[union-attr]
            bwMHz=bw,
            channelLowMHz=channel_lo,
            channelHighMHz=channel_hi,
            paprDb=papr,
        )
    now = ro.now_local()
    root = resolve_root(opts.out)
    failed = [c.label for c in result.checks if c.passed is False]
    meta = RunMeta(
        run_name="",
        run_id="",
        timestamp_local=now.isoformat(timespec="seconds"),
        timestamp_utc=now.astimezone(dt.UTC).isoformat(timespec="seconds"),
        operator=opts.operator if opts.operator is not None else ro.default_operator(),
        dut=opts.dut,
        center_MHz=center,
        notes=opts.notes,
        tech=tech.value,
        input_file=rec(trace),
        input_sha256=sha256_file(trace),
        points=int(len(t.f)),
        span_start_MHz=float(t.f[0]),
        span_stop_MHz=float(t.f[-1]),
        rbw_kHz=rbw_hz / 1e3,
        rbw_source=rbw_source,
        offset_dB=offset_db,
        offset_source=offset_source,
        offset_file=rec(offset_from) if offset_from else "",
        offset_file_sha256=offset_sha,
        antenna_gain_dBi=antenna_gain,
        method=method.value if tech in (Tech.halow, Tech.wifi24) else "",  # type: ignore[union-attr]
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
        limits_version=limits.version,
        failed_checks="; ".join(failed),
        results_folder="",
        detector=(
            detector.value  # type: ignore[union-attr]
            if tech in (Tech.wifi24, Tech.unii)
            else ""
        ),
        second_trace_file=rec(second_path) if second_path else "",
        second_trace_sha256=second_info.get("secondTraceSha256", ""),
        gnss_trace_file=rec(gnss_trace) if gnss_trace else "",
        gnss_trace_sha256=gnss_info.get("gnssTraceSha256", ""),
        gnss_antenna_gain_dBi=gnss_antenna_gain,
    )
    inputs = [p for p in (trace, offset_from, second_path, gnss_trace) if p is not None]
    run_dir, meta, warnings = write_and_log(
        root,
        meta,
        result,
        t.f,
        t.a,
        settings,
        now=now,
        stem=trace.stem,
        opts=opts,
        inputs=inputs,
    )

    # console header (the CLI prints it above the checks table)
    offset_text = f"offset {offset_db:g} dB"
    if offset_from is not None:
        offset_text = f"offset {offset_db:.2f} dB (from {offset_from} at {offset_at_mhz:.3f} MHz)"
    span = (
        f"{len(t.f)} points, {t.f[0]:.4f}–{t.f[-1]:.4f} MHz, "
        f"RBW {rbw_hz / 1e3:g} kHz (from {rbw_from}), {offset_text}, "
        f"antenna {antenna_gain:g} dBi"
    )
    header = [f"rfcomp {__version__} · {tech.value} · {trace.name}"]
    meta_l = limits.section_meta(REVIEW_SECTION[tech])
    if meta_l.review:
        header.append(
            f"In RF review: {meta_l.title} limits await RF engineer sign-off "
            "(pre-compliance use only)."
        )
    if tech in (Tech.halow, Tech.wifi24):
        line = f"{span}, band edge {method.value} method"  # type: ignore[union-attr]
        if tech == Tech.wifi24:
            line += f", {detector.value} detector"  # type: ignore[union-attr]
        header.append(line)
        c_line = f"Measured 6 dB centre {measured_c:.4f} MHz"
        if center is not None:
            c_line += f" ({(measured_c - center) * 1e3:+.1f} kHz from --center {center:g} MHz)"  # type: ignore[operator]
        elif nominal_c is not None:
            c_line += (
                f" ({(measured_c - nominal_c) * 1e3:+.1f} kHz from channel {channel}, "  # type: ignore[operator]
                f"{nominal_c:g} MHz)"
            )
        header.append(c_line)
    elif tech == Tech.unii:
        cls = unii.limit_class(sub_band, device_class.value)  # type: ignore[union-attr]
        label = limits.fcc["unii"]["subbands"][sub_band]["classes"][cls]["label"]
        header += [
            f"{span}, {detector.value} detector",  # type: ignore[union-attr]
            f"{sub_band} channel {channel} ({bw:g} MHz, {channel_lo:g}–{channel_hi:g} MHz), "
            f"{device_class.value} (limits: {label.lower()})",  # type: ignore[union-attr]
        ]
    elif tech == Tech.lte:
        b = limits.fcc["lte"]["bands"][band.value]  # type: ignore[union-attr]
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
        label = limits.fcc["cbrs"]["classes"][device_class.value]["label"]  # type: ignore[union-attr]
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
    return RunOutcome(result, run_dir, meta, settings, header, warnings)
