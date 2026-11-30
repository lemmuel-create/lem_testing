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
from rfcomp.core.trace import parse_rbw_hz, parse_trace
from rfcomp.limits import load as load_limits
from rfcomp.reports import run_outputs as ro
from rfcomp.reports.console import as_json, table
from rfcomp.reports.run_outputs import RunMeta, git_commit, sha256_file
from rfcomp.techs import halow

app = typer.Typer(help="RF compliance analysis toolkit.", no_args_is_help=True)
log_app = typer.Typer(help="Runs log (runs_log.csv) in the results root.", no_args_is_help=True)
app.add_typer(log_app, name="log")

OUT_HELP = f"Results root: one folder per run plus runs_log.csv (default {ro.DEFAULT_ROOT})."


class Tech(StrEnum):
    halow = "halow"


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
        float | None, typer.Option(help="Nominal channel centre, MHz (reported, not a limit).")
    ] = None,
    ndb: Annotated[
        int,
        typer.Option(help="Extra n-dB bandwidth to report: 6, 20 or 26. The DTS check is 6 dB."),
    ] = 6,
    method: Annotated[
        Method, typer.Option(help="Band-edge method: peak or average.")
    ] = Method.peak,
    rbw: Annotated[
        float | None,
        typer.Option(
            help="RBW the trace was taken with, kHz. Required unless the file header states it; "
            "must agree with the file when both are given."
        ),
    ] = None,
    offset: Annotated[
        float, typer.Option(help="Reference offset added to the trace (cable/attenuator), dB.")
    ] = 0.0,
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
    if ndb not in (6, 20, 26):
        raise typer.BadParameter("must be 6, 20 or 26", param_hint="--ndb")
    text = trace.read_text(encoding="utf-8", errors="replace")
    try:
        t = parse_trace(text, units, offset)
        file_rbw_hz = parse_rbw_hz(text)
    except ValueError as e:
        _fail(f"{trace}: {e}")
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
    cfg = halow.HalowConfig(
        antenna_gain_dbi=antenna_gain,
        ndb=ndb,
        band_edge_method=method.value,
        rbw_hz=rbw_hz,
    )
    result = halow.evaluate(t, cfg)

    bw = result.check("bandwidth").detail
    measured_c = (float(bw["m1MHz"]) + float(bw["m2MHz"])) / 2
    settings = {
        "trace": str(trace),
        "points": int(len(t.f)),
        "spanMHz": [float(t.f[0]), float(t.f[-1])],
        "rbwKHz": rbw_hz / 1e3,
        "rbwSource": rbw_source,
        "offsetDb": offset,
        "antennaGainDbi": antenna_gain,
        "ndb": ndb,
        "bandEdgeMethod": method.value,
        "centerMHz": center,
        "measuredCenterMHz": measured_c,
    }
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
        offset_dB=offset,
        antenna_gain_dBi=antenna_gain,
        method=method.value,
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
        header = [
            f"rfcomp {__version__} · {tech.value} · {trace.name}",
            f"{len(t.f)} points, {t.f[0]:.4f}–{t.f[-1]:.4f} MHz, "
            f"RBW {rbw_hz / 1e3:g} kHz (from {rbw_from}), offset {offset:g} dB, "
            f"antenna {antenna_gain:g} dBi, band edge {method.value} method",
        ]
        c_line = f"Measured 6 dB centre {measured_c:.4f} MHz"
        if center is not None:
            c_line += f" ({(measured_c - center) * 1e3:+.1f} kHz from --center {center:g} MHz)"
        header += [c_line, ""]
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
