"""Command-line interface for rfcomp.

Thin layer over `rfcomp.api`: parses the options, calls the service, prints the result. Help text
comes from the api input models, which the dashboard forms are built from too.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, NoReturn

import typer

from rfcomp import __version__, api
from rfcomp.api import models as m
from rfcomp.api.models import (
    DeviceClass,
    LteBand,
    LteDevice,
    Method,
    ReportFormat,
    Tech,
    Use,
)
from rfcomp.reports import run_outputs as ro
from rfcomp.reports.console import table

app = typer.Typer(help="RF compliance analysis toolkit.", no_args_is_help=True)
log_app = typer.Typer(help="Runs log (runs_log.csv) in the results root.", no_args_is_help=True)
app.add_typer(log_app, name="log")

OUT_HELP = m.OUT_HELP_TEMPLATE.format(root=ro.DEFAULT_ROOT)

__all__ = ["DeviceClass", "LteBand", "LteDevice", "Method", "Tech", "Use", "app"]


def _fail(msg: str) -> NoReturn:
    """Report bad input on stderr and exit 2."""
    typer.echo(f"Error: {msg}", err=True)
    raise typer.Exit(2)


def _input_error(e: api.InputError) -> NoReturn:
    if e.param_hint:
        raise typer.BadParameter(e.message, param_hint=e.param_hint)
    _fail(e.message)


def _print_run(out: api.RunOutcome, json_out: bool) -> NoReturn:
    for w in out.warnings:
        typer.echo(w, err=True)
    if json_out:
        typer.echo(json.dumps(out.as_json(), indent=2, ensure_ascii=False))
    else:
        typer.echo(table(out.result, out.header))
        typer.echo(f"\nResults: {out.run_dir}")
    raise typer.Exit(0 if out.result.passed else 1)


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
        typer.Argument(help=m.H_TRACE, exists=True, dir_okay=False, readable=True),
    ],
    tech: Annotated[Tech, typer.Option(help=m.H_TECH)],
    antenna_gain: Annotated[float, typer.Option("--antenna-gain", help=m.H_ANTENNA_GAIN)],
    center: Annotated[float | None, typer.Option(help=m.H_CENTER)] = None,
    ndb: Annotated[int | None, typer.Option(help=m.H_NDB)] = None,
    method: Annotated[Method | None, typer.Option(help=m.H_METHOD)] = None,
    device_class: Annotated[DeviceClass | None, typer.Option("--class", help=m.H_CLASS)] = None,
    bw: Annotated[float | None, typer.Option(help=m.H_BW)] = None,
    band: Annotated[LteBand | None, typer.Option(help=m.H_BAND)] = None,  # type: ignore[valid-type]
    device: Annotated[LteDevice | None, typer.Option(help=m.H_DEVICE)] = None,  # type: ignore[valid-type]
    channel: Annotated[int | None, typer.Option(help=m.H_CHANNEL)] = None,
    eirp_above_30deg: Annotated[
        float | None, typer.Option("--eirp-above-30deg", help=m.H_EIRP30)
    ] = None,
    channel_low: Annotated[float | None, typer.Option(help=m.H_CHANNEL_LOW)] = None,
    papr: Annotated[float | None, typer.Option(help=m.H_PAPR)] = None,
    detector: Annotated[Method | None, typer.Option(help=m.H_DETECTOR)] = None,
    average_trace: Annotated[
        Path | None,
        typer.Option(help=m.H_AVERAGE_TRACE, exists=True, dir_okay=False, readable=True),
    ] = None,
    peak_trace: Annotated[
        Path | None,
        typer.Option(help=m.H_PEAK_TRACE, exists=True, dir_okay=False, readable=True),
    ] = None,
    gnss_trace: Annotated[
        Path | None,
        typer.Option(help=m.H_GNSS_TRACE, exists=True, dir_okay=False, readable=True),
    ] = None,
    gnss_antenna_gain: Annotated[float | None, typer.Option(help=m.H_GNSS_GAIN)] = None,
    gnss_offset: Annotated[float | None, typer.Option(help=m.H_GNSS_OFFSET)] = None,
    rbw: Annotated[float | None, typer.Option(help=m.H_RBW)] = None,
    offset: Annotated[float | None, typer.Option(help=m.H_OFFSET)] = None,
    offset_from: Annotated[
        Path | None,
        typer.Option(help=m.H_OFFSET_FROM, exists=True, dir_okay=False, readable=True),
    ] = None,
    offset_col: Annotated[str | None, typer.Option(help=m.H_OFFSET_COL)] = None,
    units: Annotated[str, typer.Option(help=m.H_UNITS)] = "auto",
    json_out: Annotated[bool, typer.Option("--json", help="Print the result as JSON.")] = False,
    out: Annotated[Path | None, typer.Option(help=OUT_HELP)] = None,
    out_dir_name: Annotated[str | None, typer.Option(help=m.H_OUT_DIR_NAME)] = None,
    operator: Annotated[str | None, typer.Option(help=m.H_OPERATOR)] = None,
    dut: Annotated[str, typer.Option(help=m.H_DUT)] = "",
    notes: Annotated[str, typer.Option(help=m.H_NOTES)] = "",
    no_plot: Annotated[bool, typer.Option("--no-plot", help="Skip the plot PNG.")] = False,
) -> None:
    """Analyze a trace. Exit code 0 = PASS, 1 = FAIL, 2 = bad input."""
    inp = m.AnalyzeInput(
        trace=trace,
        tech=tech,
        antenna_gain=antenna_gain,
        center=center,
        ndb=ndb,
        method=method,
        device_class=device_class,
        bw=bw,
        band=band,
        device=device,
        channel=channel,
        eirp_above_30deg=eirp_above_30deg,
        channel_low=channel_low,
        papr=papr,
        detector=detector,
        average_trace=average_trace,
        peak_trace=peak_trace,
        gnss_trace=gnss_trace,
        gnss_antenna_gain=gnss_antenna_gain,
        gnss_offset=gnss_offset,
        rbw=rbw,
        offset=offset,
        offset_from=offset_from,
        offset_col=offset_col,
        units=units,
    )
    opts = m.RunOptions(
        out=out,
        out_dir_name=out_dir_name,
        operator=operator,
        dut=dut,
        notes=notes,
        plot=not no_plot,
    )
    try:
        outcome = api.analyze(inp, opts)
    except api.InputError as e:
        _input_error(e)
    _print_run(outcome, json_out)


@app.command()
def report(
    dut: Annotated[str, typer.Option(help=m.H_REPORT_DUT)],
    since: Annotated[str | None, typer.Option(help=m.H_SINCE)] = None,
    until: Annotated[str | None, typer.Option(help=m.H_UNTIL)] = None,
    run: Annotated[list[str] | None, typer.Option(help=m.H_RUN)] = None,
    latest_only: Annotated[bool, typer.Option("--latest-only", help=m.H_LATEST_ONLY)] = False,
    fmt: Annotated[ReportFormat, typer.Option("--format", help=m.H_FORMAT)] = ReportFormat.html,
    out: Annotated[Path | None, typer.Option(help=OUT_HELP)] = None,
    title: Annotated[str | None, typer.Option(help=m.H_TITLE)] = None,
    prepared_by: Annotated[str | None, typer.Option(help=m.H_PREPARED_BY)] = None,
) -> None:
    """One self-contained report for a device from runs already in the results root.

    Writes <out>/reports/<YYYYMMDD-HHMMSS>_<dut>_<id>/ with the HTML (plots embedded), the PDF if
    asked, and a manifest of the included runs. Exit code 0 = no FAIL, 1 = a check FAILs,
    2 = bad input.
    """
    inp = m.ReportInput(
        dut=dut,
        since=since,
        until=until,
        runs=tuple(run or ()),
        latest_only=latest_only,
        fmt=fmt,
        out=out,
        title=title,
        prepared_by=prepared_by,
    )
    try:
        res = api.build_report(inp)
    except api.InputError as e:
        _input_error(e)
    rep, folder = res.report, res.folder
    c = rep.counts
    n = len(res.entries)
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
    try:
        path, n, skipped = api.rebuild_log(out)
    except api.InputError as e:
        _input_error(e)
    except OSError as e:
        typer.echo(f"Error: could not rebuild the runs log: {e}", err=True)
        raise typer.Exit(1) from e
    for note in skipped:
        typer.echo(f"Skipped {note}", err=True)
    typer.echo(f"Rebuilt {path}: {n} run{'s' if n != 1 else ''}")


@app.command()
def serve(
    host: Annotated[
        str,
        typer.Option(
            help="Address to bind. 127.0.0.1 = this machine only; 0.0.0.0 = the office LAN. "
            "Never expose the dashboard to the internet (no login)."
        ),
    ] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="Port.")] = 8000,
    out: Annotated[
        Path | None,
        typer.Option(
            help="Results root shared with the CLI (default $RFCOMP_RESULTS, else "
            f"{ro.DEFAULT_ROOT})."
        ),
    ] = None,
    max_upload_mb: Annotated[
        float,
        typer.Option(
            "--max-upload-mb",
            min=0.001,
            help="Largest upload accepted (each file, and one form's files together), MB.",
        ),
    ] = 50.0,
) -> None:
    """Run the dashboard (office network only, no login)."""
    try:
        import uvicorn

        from rfcomp.web import create_app
    except ImportError as e:  # pragma: no cover - dependencies are installed with rfcomp
        _fail(f"the dashboard needs fastapi and uvicorn ({e}).")
    from rfcomp.web.settings import WebSettings

    try:
        settings = WebSettings.from_env(out=out, max_upload_mb=max_upload_mb)
    except OSError as e:
        _fail(f"cannot create results root: {e}")
    typer.echo(f"rfcomp {__version__} dashboard: results root {settings.root}")
    typer.echo(f"Listening on http://{host}:{port}/ (office network only; never the internet)")
    uvicorn.run(create_app(settings), host=host, port=port, log_level="info")


# ------------------------------------------------------------------------------------- coloc
coloc_app = typer.Typer(
    help="Co-location (several radios in one product): intermod, RF exposure, test plan. "
    "Takes a radio list (YAML or CSV), not a trace.",
    no_args_is_help=True,
)
app.add_typer(coloc_app, name="coloc")

RadioFile = Annotated[
    Path,
    typer.Argument(help=m.H_RADIOS, exists=True, dir_okay=False, readable=True),
]
OutOpt = Annotated[Path | None, typer.Option(help=OUT_HELP)]
OutNameOpt = Annotated[str | None, typer.Option(help=m.H_COLOC_OUT_DIR_NAME)]
OperatorOpt = Annotated[str | None, typer.Option(help=m.H_COLOC_OPERATOR)]
DutOpt = Annotated[str, typer.Option(help=m.H_COLOC_DUT)]
NotesOpt = Annotated[str, typer.Option(help=m.H_NOTES)]
JsonOpt = Annotated[bool, typer.Option("--json", help="Print the result as JSON.")]
NoPlotOpt = Annotated[bool, typer.Option("--no-plot", help="Skip the plot PNG.")]
UseOpt = Annotated[Use | None, typer.Option(help=m.H_USE)]
SepOpt = Annotated[float | None, typer.Option("--separation-cm", help=m.H_SEPARATION)]


def _coloc(fn, inp, out, out_dir_name, operator, dut, notes, json_out, no_plot) -> NoReturn:  # noqa: ANN001
    opts = m.RunOptions(
        out=out,
        out_dir_name=out_dir_name,
        operator=operator,
        dut=dut,
        notes=notes,
        plot=not no_plot,
    )
    try:
        outcome = fn(inp, opts)
    except api.InputError as e:
        _input_error(e)
    _print_run(outcome, json_out)


@coloc_app.command("im")
def coloc_im(
    radios_file: RadioFile,
    harmonics: Annotated[int, typer.Option(min=2, max=10, help=m.H_HARMONICS)] = 10,
    im5: Annotated[bool, typer.Option("--im5", help=m.H_IM5)] = False,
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
    inp = m.ColocImInput(radios_file=radios_file, harmonics=harmonics, im5=im5)
    _coloc(api.coloc_im, inp, out, out_dir_name, operator, dut, notes, json_out, no_plot)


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
    inp = m.ColocMpeInput(radios_file=radios_file, use=use, separation_cm=separation_cm)
    _coloc(api.coloc_mpe, inp, out, out_dir_name, operator, dut, notes, json_out, no_plot)


@coloc_app.command("plan")
def coloc_plan(
    radios_file: RadioFile,
    use: UseOpt = None,
    separation_cm: SepOpt = None,
    antenna_spacing_cm: Annotated[
        float | None, typer.Option("--antenna-spacing-cm", help=m.H_SPACING)
    ] = None,
    mains: Annotated[bool | None, typer.Option("--mains/--no-mains", help=m.H_MAINS)] = None,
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
    inp = m.ColocPlanInput(
        radios_file=radios_file,
        use=use,
        separation_cm=separation_cm,
        antenna_spacing_cm=antenna_spacing_cm,
        mains=mains,
    )
    _coloc(api.coloc_plan, inp, out, out_dir_name, operator, dut, notes, json_out, no_plot)


if __name__ == "__main__":
    app()
