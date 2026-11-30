"""Shared steps of every run: results root, run folder name, writing the folder, the runs log."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from rfcomp.api.errors import InputError
from rfcomp.api.models import RunOptions
from rfcomp.core.result import Result
from rfcomp.reports import run_outputs as ro
from rfcomp.reports.run_outputs import RunMeta

INPUTS_DIR = ro.INPUTS_DIR


def check_out_dir_name(name: str | None) -> None:
    if name is not None and (not name.strip() or Path(name).name != name or name.startswith(".")):
        raise InputError(f"--out-dir-name must be a plain folder name, got {name!r}.")


def resolve_root(out: Path | None) -> Path:
    try:
        return ro.resolve_root(out)
    except OSError as e:
        raise InputError(f"cannot create results root: {e}") from e


def record_path(opts: RunOptions) -> Callable[[Path], str]:
    """How an input file is recorded: as given (CLI), or as its copy in `<run>/inputs/`."""
    if opts.keep_inputs:
        return lambda p: f"{INPUTS_DIR}/{p.name}"
    return str


def write_and_log(
    root: Path,
    meta: RunMeta,
    result: Result,
    f: np.ndarray | None,
    a: np.ndarray | None,
    settings: dict[str, Any],
    *,
    now: dt.datetime,
    stem: str,
    opts: RunOptions,
    inputs: Sequence[Path] = (),
    tables: ro.Tables | None = None,
    plotter: ro.Plotter | None = None,
) -> tuple[Path, RunMeta, list[str]]:
    """Write the run folder, then rebuild the runs log. Returns (folder, metadata, warnings)."""
    keep = None
    if opts.keep_inputs:
        keep = {}
        for p in inputs:
            if p.name in keep:
                raise InputError(f"two input files are both named {p.name!r}.")
            keep[p.name] = p
    try:
        run_dir, meta = ro.write_run(
            root,
            meta,
            result,
            f,
            a,
            settings,
            now=now,
            stem=stem,
            name=opts.out_dir_name,
            plot=opts.plot,
            tables=tables,
            plotter=plotter,
            inputs=keep,
        )
    except FileExistsError as e:
        raise InputError(
            f"{e}; choose another --out-dir-name (existing runs are never overwritten)."
        ) from e
    warnings: list[str] = []
    try:
        ro.rebuild_log(root)
    except Exception as e:  # noqa: BLE001 - the run itself is complete
        warnings.append(f"Warning: runs log not rebuilt ({e}); run `rfcomp log rebuild`.")
    return run_dir, meta, warnings
