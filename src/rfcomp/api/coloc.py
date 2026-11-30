"""`coloc im | mpe | plan`: co-location analyses of a radio list, written as runs."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from rfcomp import __version__
from rfcomp.api.analyze import RunOutcome
from rfcomp.api.errors import InputError
from rfcomp.api.models import ColocImInput, ColocMpeInput, ColocPlanInput, RunOptions
from rfcomp.api.runs import check_out_dir_name, record_path, resolve_root, write_and_log
from rfcomp.coloc import radiolist
from rfcomp.core.result import Result
from rfcomp.limits import load as load_limits
from rfcomp.reports import run_outputs as ro
from rfcomp.reports.run_outputs import RunMeta, git_commit, sha256_file

COLOC_REVIEW_BANNER = (
    "In RF review: the co-location tools and the RF exposure limits await RF engineer "
    "sign-off (pre-compliance use only)."
)


def _merge(name: str, cli: object, file: object) -> object:
    """A product value from the command line or the file; both given must agree."""
    if cli is not None and file is not None and cli != file:
        raise InputError(f"{name} is {file} in the radio list but {cli} on the command line.")
    return cli if cli is not None else file


def load_radios(path: Path, need: radiolist.Need) -> radiolist.RadioList:
    try:
        rl = radiolist.load_file(path)
        radiolist.require(rl, need)
    except radiolist.RadioListError as e:
        raise InputError(str(e)) from e
    except OSError as e:
        raise InputError(f"{path}: {e}") from e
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


def _plot_title(meta: RunMeta, what: str) -> tuple[str, str]:
    title = f"{what} · {Path(meta.input_file).name}" + (f" · {meta.dut}" if meta.dut else "")
    footer = (
        f"{meta.run_name} · {meta.timestamp_local} · rfcomp {meta.rfcomp_version} "
        f"({meta.git_commit}) · limits {meta.limits_version} · input {meta.input_file}"
    )
    return title, footer


def _coloc_run(
    *,
    cmd: str,
    rl: radiolist.RadioList,
    path: Path,
    result: Result,
    settings: dict[str, Any],
    tables: ro.Tables,
    plotter: ro.Plotter,
    header: list[str],
    opts: RunOptions,
    use: str = "",
    separation: float | None = None,
    spacing: float | None = None,
) -> RunOutcome:
    tech = f"coloc-{cmd}"
    now = ro.now_local()
    check_out_dir_name(opts.out_dir_name)
    root = resolve_root(opts.out)
    rec = record_path(opts)
    settings = {**settings, "radioList": rec(path)}
    failed = [c.label for c in result.checks if c.passed is False]
    meta = RunMeta(
        run_name="",
        run_id="",
        timestamp_local=now.isoformat(timespec="seconds"),
        timestamp_utc=now.astimezone(dt.UTC).isoformat(timespec="seconds"),
        operator=opts.operator if opts.operator is not None else ro.default_operator(),
        dut=opts.dut,
        center_MHz=None,
        notes=opts.notes,
        tech=tech,
        input_file=rec(path),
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
    run_dir, meta, warnings = write_and_log(
        root,
        meta,
        result,
        None,
        None,
        settings,
        now=now,
        stem=path.stem,
        opts=opts,
        inputs=[path],
        tables=tables,
        plotter=plotter,
    )
    top = [f"rfcomp {__version__} · {tech} · {path.name}", COLOC_REVIEW_BANNER]
    return RunOutcome(result, run_dir, meta, settings, [*top, *header, ""], warnings)


def coloc_im(inp: ColocImInput, opts: RunOptions) -> RunOutcome:
    """Harmonics and intermod products vs §15.205 restricted bands and the host's receivers."""
    from rfcomp.coloc import im as coloc_im_mod

    radios_file, harmonics, im5 = inp.radios_file, inp.harmonics, inp.im5
    rl = load_radios(radios_file, "im")
    run = coloc_im_mod.evaluate(rl.radios(), coloc_im_mod.ImConfig(harmonics, im5))
    rows = run.rows()
    cols = list(rows[0]) if rows else ["product"]

    def plotter(png: Path, meta: RunMeta) -> None:
        from rfcomp.reports.plot_coloc import plot_im

        title, footer = _plot_title(meta, "Co-location intermod")
        plot_im(png, run, title=title, footer=footer)

    n_r = sum(1 for c in run.result.checks if c.measure)
    settings: dict[str, Any] = {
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
    return _coloc_run(
        cmd="im",
        rl=rl,
        path=radios_file,
        result=run.result,
        settings=settings,
        tables={"products": (cols, rows)},
        plotter=plotter,
        header=header,
        opts=opts,
    )


def coloc_mpe(inp: ColocMpeInput, opts: RunOptions) -> RunOutcome:
    """Simultaneous-transmission RF exposure: per-radio ratios and their sum (≤ 1)."""
    from rfcomp.coloc import mpe as coloc_mpe_mod

    radios_file = inp.radios_file
    rl = load_radios(radios_file, "mpe")
    mode = _merge("use", inp.use.value if inp.use else None, rl.use)
    d = _merge("separation_cm", inp.separation_cm, rl.separation_cm)
    if mode is None or d is None:
        raise InputError(
            "coloc mpe needs --use and --separation-cm (or use / separation_cm in the file)."
        )
    min_d = load_limits().sar_exemption.dMinCm
    if float(d) < min_d:  # type: ignore[arg-type]
        raise InputError(f"--separation-cm must be at least {min_d:g} cm.")
    cfg = coloc_mpe_mod.MpeConfig(mode=mode, separation_cm=float(d))  # type: ignore[arg-type]
    run = coloc_mpe_mod.evaluate(rl.radios(), cfg)
    rows = run.rows()
    cols = list(rows[0]) if rows else ["radio"]

    def plotter(png: Path, meta: RunMeta) -> None:
        from rfcomp.reports.plot_coloc import plot_mpe

        title, footer = _plot_title(meta, "Co-location RF exposure")
        plot_mpe(png, run, title=title, footer=footer)

    settings: dict[str, Any] = {
        "radioList": str(radios_file),
        "use": mode,
        "separationCm": float(d),  # type: ignore[arg-type]
        "minDistanceCm": run.min_distance_cm,
    }
    s = next(c for c in run.result.checks if c.detail.get("key") == "exposure_sum")
    header = [
        f"{len(rl.rows)} radios, {mode} use at {float(d):g} cm"  # type: ignore[arg-type]
        + (f": {s.detail['result']}" if "result" in s.detail else "")
        + (f"; minimum MPE separation {run.min_distance_cm:.2f} cm" if run.min_distance_cm else ""),
    ]
    return _coloc_run(
        cmd="mpe",
        rl=rl,
        path=radios_file,
        result=run.result,
        settings=settings,
        tables={"exposure": (cols, rows)},
        plotter=plotter,
        header=header,
        opts=opts,
        use=str(mode),
        separation=float(d),  # type: ignore[arg-type]
    )


PLAN_COLUMNS = [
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
]


def coloc_plan(inp: ColocPlanInput, opts: RunOptions) -> RunOutcome:
    """Certification path per radio and the lab test matrix (every channel of each band)."""
    from rfcomp.coloc import plan as coloc_plan_mod

    radios_file = inp.radios_file
    rl = load_radios(radios_file, "plan")
    mode = _merge("use", inp.use.value if inp.use else None, rl.use)
    d = _merge("separation_cm", inp.separation_cm, rl.separation_cm)
    sp = _merge("antenna_spacing_cm", inp.antenna_spacing_cm, rl.antenna_spacing_cm)
    m = _merge("mains", inp.mains, rl.mains)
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
        raise InputError(f"coloc plan needs {', '.join(missing)} (or the same values in the file).")
    min_d = load_limits().sar_exemption.dMinCm
    if float(d) < min_d:  # type: ignore[arg-type]
        raise InputError(f"--separation-cm must be at least {min_d:g} cm.")
    if float(sp) < 0:  # type: ignore[arg-type]
        raise InputError("--antenna-spacing-cm must be ≥ 0.")
    cfg = coloc_plan_mod.PlanConfig(
        use=mode,  # type: ignore[arg-type]
        separation_cm=float(d),  # type: ignore[arg-type]
        antenna_spacing_cm=float(sp),  # type: ignore[arg-type]
        mains=bool(m),
        product=opts.dut or rl.product or "",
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

    settings: dict[str, Any] = {
        "radioList": str(radios_file),
        "use": mode,
        "separationCm": float(d),  # type: ignore[arg-type]
        "antennaSpacingCm": float(sp),  # type: ignore[arg-type]
        "mains": bool(m),
        "colocated": p.coloc,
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
    return _coloc_run(
        cmd="plan",
        rl=rl,
        path=radios_file,
        result=run.result,
        settings=settings,
        tables={"paths": (["radio", "path", "why"], path_rows), "plan": (PLAN_COLUMNS, matrix)},
        plotter=plotter,
        header=header,
        opts=opts,
        use=str(mode),
        separation=float(d),  # type: ignore[arg-type]
        spacing=float(sp),  # type: ignore[arg-type]
    )
