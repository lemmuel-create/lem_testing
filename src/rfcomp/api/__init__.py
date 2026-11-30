"""Service layer shared by the CLI and the dashboard.

Plain functions over typed inputs (`rfcomp.api.models`): each validates, runs the analysis, writes
the run (or report) folder and the runs log, and returns the outcome. Bad input raises
`InputError`. Nothing here imports typer or fastapi.
"""

from rfcomp.api.analyze import RunOutcome, analyze
from rfcomp.api.coloc import coloc_im, coloc_mpe, coloc_plan
from rfcomp.api.errors import InputError
from rfcomp.api.report import ReportOutcome, build_report, rebuild_log

__all__ = [
    "InputError",
    "ReportOutcome",
    "RunOutcome",
    "analyze",
    "build_report",
    "coloc_im",
    "coloc_mpe",
    "coloc_plan",
    "rebuild_log",
]
