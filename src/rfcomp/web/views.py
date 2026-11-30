"""Read-only views of the results root: runs, the runs log, reports. Names are validated here.

Every run, report and file name in a URL is checked against what exists in the root (exact name
from a directory listing, no separators, not hidden), so a URL can never reach outside it.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rfcomp.reports import device_report as dr
from rfcomp.reports import run_outputs as ro

NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,254}")
PAGE_SIZE = 50
VERDICTS = ("PASS", "FAIL")


class NotFound(LookupError):
    pass


def _child(parent: Path, name: str, *, want_dir: bool) -> Path:
    """`parent/name` if `name` is a plain, listed, non-hidden entry of the right kind."""
    if not NAME_RE.fullmatch(name or "") or name in (".", ".."):
        raise NotFound(name)
    try:
        listed = set(os.listdir(parent))
    except OSError:
        raise NotFound(name) from None
    if name not in listed:
        raise NotFound(name)
    p = parent / name
    if p.is_symlink() or not (p.is_dir() if want_dir else p.is_file()):
        raise NotFound(name)
    return p


def run_folder(root: Path, name: str) -> Path:
    if name == ro.REPORTS_DIR:
        raise NotFound(name)
    d = _child(root, name, want_dir=True)
    if not (d / f"{name}_run.json").is_file():
        raise NotFound(name)
    return d


def run_file(root: Path, name: str, rel: str) -> Path:
    """A file in a run folder: `<file>` or `inputs/<file>`."""
    d = run_folder(root, name)
    parts = rel.split("/")
    if len(parts) == 2 and parts[0] == ro.INPUTS_DIR:
        return _child(_child(d, ro.INPUTS_DIR, want_dir=True), parts[1], want_dir=False)
    if len(parts) != 1:
        raise NotFound(rel)
    return _child(d, parts[0], want_dir=False)


def run_files(folder: Path) -> list[str]:
    """Every file of a run, relative to its folder (inputs/ included)."""
    out = sorted(p.name for p in folder.iterdir() if p.is_file() and not p.name.startswith("."))
    inp = folder / ro.INPUTS_DIR
    if inp.is_dir() and not inp.is_symlink():
        out += sorted(
            f"{ro.INPUTS_DIR}/{p.name}"
            for p in inp.iterdir()
            if p.is_file() and not p.name.startswith(".")
        )
    return out


@dataclass
class RunView:
    name: str
    tech: str
    run: dict[str, Any]
    settings: list[tuple[str, str]]
    checks: list[dict[str, Any]]
    overall: str
    verdict: str
    banner: str | None
    tables: list[dict[str, Any]]
    inputs: list[tuple[str, str, str]]
    files: list[str]
    plot: str | None
    is_coloc: bool
    gnss_hits: list[str] = field(default_factory=list)


def run_view(root: Path, name: str) -> RunView:
    folder = run_folder(root, name)
    try:
        e = dr._load_entry(root, folder.name)
    except dr.ReportError:
        raise NotFound(name) from None
    verdict = str(e.run.get("verdict") or e.doc.get("verdict") or "")
    files = run_files(folder)
    plot = f"{name}_plot.png" if f"{name}_plot.png" in files else None
    return RunView(
        name=name,
        tech=e.tech,
        run=e.run,
        settings=dr._settings_rows(e),
        checks=[dr._check_row(c) for c in e.checks],
        overall=dr._overall_line(e.checks, verdict),
        verdict=verdict,
        banner=dr._review_banner(e),
        tables=dr._tables(e),
        inputs=dr._inputs(e),
        files=files,
        plot=plot,
        is_coloc=e.is_coloc,
        gnss_hits=list((e.doc.get("settings") or {}).get("gnssL1Hits") or []),
    )


# --------------------------------------------------------------------------------- runs log
def read_log(root: Path) -> list[dict[str, str]]:
    """runs_log.csv rows, newest first ([] if there is no log yet)."""
    path = root / ro.LOG_NAME
    if not path.is_file():
        return []
    with open(path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    rows.sort(key=lambda r: (r.get("timestamp_utc", ""), r.get("run_name", "")), reverse=True)
    return rows


def duts(rows: list[dict[str, str]]) -> list[str]:
    return sorted({r["dut"] for r in rows if r.get("dut")}, key=str.casefold)


def verdict_counts(rows: list[dict[str, str]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for r in rows:
        v = r.get("verdict") or "—"
        out[v] = out.get(v, 0) + 1
    return dict(sorted(out.items()))


@dataclass
class HistoryFilter:
    dut: str = ""
    tech: str = ""
    verdict: str = ""
    since: dt.date | None = None
    until: dt.date | None = None
    page: int = 1

    def query(self, **over: Any) -> str:
        from urllib.parse import urlencode

        d = {
            "dut": self.dut,
            "tech": self.tech,
            "verdict": self.verdict,
            "since": self.since.isoformat() if self.since else "",
            "until": self.until.isoformat() if self.until else "",
            "page": self.page,
        }
        d.update(over)
        return urlencode({k: v for k, v in d.items() if v not in ("", None, 1)})


def filter_rows(rows: list[dict[str, str]], f: HistoryFilter) -> list[dict[str, str]]:
    def keep(r: dict[str, str]) -> bool:
        if f.dut and r.get("dut") != f.dut:
            return False
        if f.tech and r.get("tech") != f.tech:
            return False
        if f.verdict and r.get("verdict") != f.verdict:
            return False
        if f.since or f.until:
            try:
                d = dt.date.fromisoformat(r.get("timestamp_local", "")[:10])
            except ValueError:
                return False
            if (f.since and d < f.since) or (f.until and d > f.until):
                return False
        return True

    return [r for r in rows if keep(r)]


# ------------------------------------------------------------------------------------ reports
def reports_dir(root: Path) -> Path:
    return root / ro.REPORTS_DIR


def report_folder(root: Path, name: str) -> Path:
    base = reports_dir(root)
    if not base.is_dir():
        raise NotFound(name)
    d = _child(base, name, want_dir=True)
    if not (d / f"{name}_manifest.json").is_file():
        raise NotFound(name)
    return d


def report_file(root: Path, name: str, fname: str) -> Path:
    return _child(report_folder(root, name), fname, want_dir=False)


def manifest(folder: Path) -> dict[str, Any]:
    try:
        return json.loads((folder / f"{folder.name}_manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def list_reports(root: Path) -> list[dict[str, Any]]:
    base = reports_dir(root)
    if not base.is_dir():
        return []
    out = []
    for d in base.iterdir():
        if d.name.startswith(".") or not d.is_dir() or d.is_symlink():
            continue
        m = manifest(d)
        if not m:
            continue
        out.append({"name": d.name, **m, "n_runs": len(m.get("runs", []))})
    out.sort(key=lambda r: (str(r.get("generated", "")), r["name"]), reverse=True)
    return out


# --------------------------------------------------------------------------------- radio lists
def saved_radio_lists(root: Path, rows: list[dict[str, str]]) -> list[dict[str, str]]:
    """Radio lists of earlier co-location runs, newest first, one per distinct file.

    Dashboard runs kept the uploaded file in `<run>/inputs/`; CLI runs offer
    `<run>_radios_used.csv` (the list as used, which loads back with `rfcomp coloc`).
    """
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for r in rows:
        if not str(r.get("tech", "")).startswith("coloc-"):
            continue
        name = r.get("run_name", "")
        try:
            folder = run_folder(root, name)
        except NotFound:
            continue
        rel = ""
        inp = r.get("input_file", "")
        if inp.startswith(f"{ro.INPUTS_DIR}/") and (folder / inp).is_file():
            rel = inp
        elif (folder / f"{name}_radios_used.csv").is_file():
            rel = f"{name}_radios_used.csv"
        if not rel:
            continue
        key = r.get("input_sha256", "") if rel == inp else f"{name}:{rel}"
        if key in seen:
            continue
        seen.add(key)
        out.append(
            {
                "value": f"{name}/{rel}",
                "label": f"{Path(rel).name} · {r.get('dut') or 'no DUT'} · "
                f"{r.get('timestamp_local', '')[:16].replace('T', ' ')} ({r.get('tech')})",
            }
        )
    return out
