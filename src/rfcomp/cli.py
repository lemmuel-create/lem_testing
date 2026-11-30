"""Command-line interface for rfcomp."""

from __future__ import annotations

import datetime as dt
import json
import math
from dataclasses import asdict
from enum import StrEnum
from pathlib import Path
from typing import Annotated, NoReturn

import typer

from rfcomp import __version__
from rfcomp.core import vna
from rfcomp.core.measure import n_db_bandwidth
from rfcomp.core.trace import parse_rbw_hz, parse_trace
from rfcomp.limits import load as load_limits
from rfcomp.reports import run_outputs as ro
from rfcomp.reports.console import as_json, table
from rfcomp.reports.run_outputs import RunMeta, git_commit, sha256_file
from rfcomp.techs import cbrs, halow, lte

app = typer.Typer(help="RF compliance analysis toolkit.", no_args_is_help=True)
log_app = typer.Typer(help="Runs log (runs_log.csv) in the results root.", no_args_is_help=True)
app.add_typer(log_app, name="log")

OUT_HELP = f"Results root: one folder per run plus runs_log.csv (default {ro.DEFAULT_ROOT})."


class Tech(StrEnum):
    halow = "halow"
    cbrs = "cbrs"
    lte = "lte"


class DeviceClass(StrEnum):
    eud = "eud"
    catA = "catA"
    catB = "catB"


_LIMITS = load_limits()
LteBand = StrEnum("LteBand", {k: k for k in _LIMITS.fcc["lte"]["bands"]})
LteDevice = StrEnum("LteDevice", {c: c for c in _LIMITS.lte_device_class.classes})

# which --tech each tech-specific option belongs to
OPTION_TECHS = {
    "--ndb": {Tech.halow},
    "--method": {Tech.halow},
    "--class": {Tech.cbrs},
    "--band": {Tech.lte},
    "--device": {Tech.lte},
    "--bw": {Tech.cbrs, Tech.lte},
    "--channel-low": {Tech.cbrs, Tech.lte},
    "--papr": {Tech.cbrs, Tech.lte},
}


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
            help="Channel centre, MHz. HaLow: nominal, reported only. CBRS, LTE: sets the "
            "channel with --bw (or use --channel-low)."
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
        Method | None, typer.Option(help="HaLow band-edge method: peak (default) or average.")
    ] = None,
    device_class: Annotated[
        DeviceClass | None,
        typer.Option("--class", help="CBRS device class: eud, catA or catB (required for cbrs)."),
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
    bw: Annotated[
        float | None,
        typer.Option(help="CBRS, LTE channel bandwidth, MHz (one the band lists)."),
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
        "--band": band,
        "--device": device,
        "--bw": bw,
        "--channel-low": channel_low,
        "--papr": papr,
    }
    wrong = [k for k, v in given.items() if v is not None and tech not in OPTION_TECHS[k]]
    if wrong:
        groups: dict[str, list[str]] = {}
        for k in wrong:
            groups.setdefault(" or ".join(sorted(OPTION_TECHS[k])), []).append(k)
        _fail(" ".join(f"{', '.join(v)} only apply to --tech {t}." for t, v in groups.items()))
    lte_cfg0: lte.LteConfig | None = None
    if tech == Tech.halow:
        ndb = 6 if ndb is None else ndb
        method = method or Method.peak
        if ndb not in (6, 20, 26):
            raise typer.BadParameter("must be 6, 20 or 26", param_hint="--ndb")
        channel_lo = channel_hi = None
    elif tech == Tech.cbrs:
        if device_class is None or bw is None:
            _fail("--tech cbrs needs --class and --bw.")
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
        if bw not in _LIMITS.fcc["cbrs"]["bwsMHz"]:
            _fail(f"--bw must be one of {_LIMITS.fcc['cbrs']['bwsMHz']} MHz.")
        channel_lo, channel_hi = cbrs_cfg0.edges()
    else:
        missing = [k for k in ("--band", "--device", "--bw") if given[k] is None]
        if missing:
            _fail(f"--tech lte needs {', '.join(missing)}.")
        if (channel_low is None) == (center is None):
            _fail("--tech lte needs exactly one of --channel-low or --center.")
        assert band is not None and device is not None and bw is not None
        bws = _LIMITS.fcc["lte"]["bands"][band.value]["bwsMHz"]
        if bw not in bws:
            _fail(f"--bw must be one of {bws} MHz for {band.value}.")
        lte_cfg0 = lte.LteConfig(
            band=band.value,
            bw_mhz=bw,
            device_class=device.value,
            antenna_gain_dbi=antenna_gain,
            low_mhz=channel_low,
            center_mhz=center if channel_low is None else None,
            papr_db=papr,
        )
        channel_lo, channel_hi = lte_cfg0.edges()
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
    if offset_from is not None:
        try:
            sweep = vna.load_sweep(offset_from, offset_col or vna.DEFAULT_COL)
            if tech in (Tech.cbrs, Tech.lte):
                offset_at_mhz = (channel_lo + channel_hi) / 2  # type: ignore[operator]
            elif center is not None:
                offset_at_mhz = center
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
    elif tech == Tech.cbrs:
        result = cbrs.evaluate(t, cbrs_cfg0.model_copy(update={"rbw_hz": rbw_hz}))
    else:
        assert lte_cfg0 is not None
        result = lte.evaluate(t, lte_cfg0.model_copy(update={"rbw_hz": rbw_hz}))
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
    else:
        settings.update(
            deviceClass=device_class.value if tech == Tech.cbrs else device.value,  # type: ignore[union-attr]
            bwMHz=bw,
            channelLowMHz=channel_lo,
            channelHighMHz=channel_hi,
            paprDb=papr,
        )
        if tech == Tech.lte:
            settings.update(band=band.value)  # type: ignore[union-attr]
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
        method=method.value if tech == Tech.halow else "",
        device_class=(
            device_class.value  # type: ignore[union-attr]
            if tech == Tech.cbrs
            else device.value  # type: ignore[union-attr]
            if tech == Tech.lte
            else ""
        ),
        band=band.value if band is not None else "",
        bw_mhz=bw if tech in (Tech.cbrs, Tech.lte) else None,
        channel_low_MHz=channel_lo,
        channel_high_MHz=channel_hi,
        papr_db=papr,
        verdict=result.verdict,
        n_fail=len(failed),
        rfcomp_version=__version__,
        git_commit=git_commit(),
        limits_version=load_limits().version,
        failed_checks="; ".join(failed),
        results_folder="",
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
        if tech == Tech.halow:
            header.append(f"{span}, band edge {method.value} method")
            c_line = f"Measured 6 dB centre {measured_c:.4f} MHz"
            if center is not None:
                c_line += f" ({(measured_c - center) * 1e3:+.1f} kHz from --center {center:g} MHz)"
            header.append(c_line)
        elif tech == Tech.lte:
            b = _LIMITS.fcc["lte"]["bands"][band.value]  # type: ignore[union-attr]
            header += [
                span,
                f"{band.value} {b['name']} (uplink {b['ulLoMHz']:g}–{b['ulHiMHz']:g} MHz), "  # type: ignore[union-attr]
                f"{device.value} station, {bw:g} MHz channel "  # type: ignore[union-attr]
                f"{channel_lo:.3f}–{channel_hi:.3f} MHz"
                + (f", PAPR {papr:g} dB" if papr is not None else ""),
            ]
        else:
            label = load_limits().fcc["cbrs"]["classes"][device_class.value]["label"]
            header += [
                span,
                f"{label}, {bw:g} MHz channel {channel_lo:.3f}–{channel_hi:.3f} MHz"
                + (f", PAPR {papr:g} dB" if papr is not None else ""),
            ]
        header.append("")
        typer.echo(table(result, header))
        typer.echo(f"\nResults: {run_dir}")
    raise typer.Exit(0 if result.passed else 1)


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


if __name__ == "__main__":
    app()
