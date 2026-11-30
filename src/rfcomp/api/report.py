"""`report`: one device report from runs already in the results root; `log rebuild`."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from pathlib import Path

from rfcomp.api.errors import InputError
from rfcomp.api.models import ReportFormat, ReportInput
from rfcomp.reports import device_report as dr
from rfcomp.reports import run_outputs as ro


@dataclass
class ReportOutcome:
    folder: Path
    name: str
    report: dr.Report
    entries: list[dr.RunEntry]


def parse_date(name: str, value: str | None) -> dt.date | None:
    if value is None:
        return None
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        raise InputError(f"{name} must be YYYY-MM-DD, got {value!r}.") from None


def existing_root(out: Path | None) -> Path:
    root = Path(out if out is not None else ro.DEFAULT_ROOT).expanduser()
    if not root.is_dir():
        raise InputError(f"results root {root} does not exist.")
    return root


def selection(inp: ReportInput) -> dr.Selection:
    return dr.Selection(
        dut=inp.dut,
        since=parse_date("--since", inp.since),
        until=parse_date("--until", inp.until),
        runs=tuple(inp.runs),
        latest_only=inp.latest_only,
    )


def build_report(inp: ReportInput) -> ReportOutcome:
    """Select the runs, render the report and write `<root>/reports/<name>/`."""
    sel = selection(inp)
    if inp.fmt != ReportFormat.html and not dr.pdf_available():
        raise InputError(dr.PDF_MISSING)
    root = existing_root(inp.out)
    now = ro.now_local()
    try:
        entries = dr.select_runs(root, sel)
        rep = dr.build(
            entries,
            sel,
            title=inp.title or f"Pre-compliance report: {inp.dut}",
            prepared_by=inp.prepared_by if inp.prepared_by is not None else ro.default_operator(),
            generated=now,
        )
    except dr.ReportError as e:
        raise InputError(str(e)) from e
    folder, name = dr.write_report(root, rep, sel, fmt_=inp.fmt.value, now=now)
    return ReportOutcome(folder, name, rep, entries)


def rebuild_log(out: Path | None) -> tuple[Path, int, list[str]]:
    """`rfcomp log rebuild`. Raises InputError if the root is missing, OSError if not writable."""
    return ro.rebuild_log(existing_root(out))
