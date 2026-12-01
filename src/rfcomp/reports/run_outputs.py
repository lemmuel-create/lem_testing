"""Per-run output folders and the runs log.

Each `rfcomp analyze` run writes `<root>/<run>/` (root default `~/rfcomp-results`), where `<run>` is
`<YYYYMMDD-HHMMSS>_<tech>_<file-stem>_<run_id>`, containing `<run>_plot.png`, `<run>_checks.csv`,
`<run>_run.json` and `<run>_trace_used.csv`. `rfcomp coloc` runs (tech `coloc-im`, `coloc-mpe`,
`coloc-plan`) have no trace: they write `<run>_radios_used.csv` and their own tables instead.
Dashboard runs also keep copies of their uploaded input files in `<run>/inputs/`.
Files are written into a hidden temp folder that is renamed into place when complete.
Existing folders are never overwritten or deleted.

`<root>/runs_log.csv` is derived data: it is rebuilt from the `<run>_run.json` files after every run
(newest first) and by `rfcomp log rebuild`. The rebuild holds an exclusive lock on the root folder
(flock), so concurrent runs (CLI processes or dashboard requests) never interleave their writes.
"""

from __future__ import annotations

import csv
import datetime as dt
import getpass
import hashlib
import json
import logging
import os
import secrets
import shutil
import subprocess
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np

from rfcomp.core.result import Result
from rfcomp.reports.console import as_json, status

_log = logging.getLogger("rfcomp")

DEFAULT_ROOT = "~/rfcomp-results"
TMP_PREFIX = ".tmp-"
MAX_NAME_ATTEMPTS = 20

CHECKS_COLUMNS = [
    "run_id",
    "check",
    "value",
    "unit",
    "limit",
    "margin",
    "result",
    "cite",
    "review",
    "note",
]
LOG_COLUMNS = [
    "run_name",
    "run_id",
    "timestamp_local",
    "timestamp_utc",
    "operator",
    "dut",
    "center_MHz",
    "notes",
    "tech",
    "input_file",
    "input_sha256",
    "points",
    "span_start_MHz",
    "span_stop_MHz",
    "rbw_kHz",
    "rbw_source",
    "offset_dB",
    "offset_source",
    "offset_file",
    "offset_file_sha256",
    "antenna_gain_dBi",
    "method",
    "device_class",
    "band",
    "bw_mhz",
    "channel_low_MHz",
    "channel_high_MHz",
    "papr_db",
    "channel",
    "sub_band",
    "eirp_above_30deg_dBm",
    "detector",
    "second_trace_file",
    "second_trace_sha256",
    "gnss_trace_file",
    "gnss_trace_sha256",
    "gnss_antenna_gain_dBi",
    "radios",
    "use_condition",
    "separation_cm",
    "antenna_spacing_cm",
    "verdict",
    "n_fail",
    "n_measure",
    "rfcomp_version",
    "git_commit",
    "limits_version",
    "failed_checks",
    "results_folder",
]
LOG_NAME = "runs_log.csv"
INPUTS_DIR = "inputs"  # dashboard runs: copies of the uploaded input files
REPORTS_DIR = "reports"  # `rfcomp report` output, next to the run folders


@dataclass(frozen=True)
class RunMeta:
    run_name: str
    run_id: str  # 6-character random id
    timestamp_local: str
    timestamp_utc: str
    operator: str
    dut: str
    center_MHz: float | None
    notes: str
    tech: str
    input_file: str
    input_sha256: str
    points: int | None  # trace points (None for coloc runs, which take a radio list)
    span_start_MHz: float | None
    span_stop_MHz: float | None
    rbw_kHz: float | None
    rbw_source: str  # "flag" | "file" ("" for coloc)
    offset_dB: float | None
    offset_source: str  # "flag" | "vna" | "none" ("" for coloc)
    offset_file: str
    offset_file_sha256: str
    antenna_gain_dBi: float | None
    method: str
    device_class: str  # CBRS: eud | catA | catB; LTE: mobile | portable | fixed
    band: str  # LTE band, e.g. B66
    bw_mhz: float | None
    channel_low_MHz: float | None
    channel_high_MHz: float | None
    papr_db: float | None
    channel: int | None  # Wi-Fi channel number
    sub_band: str  # U-NII sub-band
    eirp_above_30deg_dBm: float | None  # U-NII-1 outdoor AP input
    verdict: str
    n_fail: int
    rfcomp_version: str
    git_commit: str
    limits_version: str
    failed_checks: str  # "; "-separated labels of failing checks
    results_folder: str
    detector: str = ""  # Wi-Fi main-trace detector: peak | average
    second_trace_file: str = ""  # Wi-Fi other-detector trace (--average-trace / --peak-trace)
    second_trace_sha256: str = ""
    gnss_trace_file: str = ""  # LTE Band 13 second trace for §27.53(f)
    gnss_trace_sha256: str = ""
    gnss_antenna_gain_dBi: float | None = None
    radios: int | None = None  # coloc: radios in the list
    use_condition: str = ""  # coloc mpe / plan: mobile | portable
    separation_cm: float | None = None  # coloc mpe / plan: distance to people
    antenna_spacing_cm: float | None = None  # coloc plan
    n_measure: int = 0  # checks with status MEASURE (coloc im: products to measure)


def resolve_root(out: str | Path | None) -> Path:
    """Results root (`--out`, else ~/rfcomp-results), `~` expanded; created if missing."""
    root = Path(out if out is not None else DEFAULT_ROOT).expanduser()
    root.mkdir(parents=True, exist_ok=True)
    return root


def now_local() -> dt.datetime:
    return dt.datetime.now().astimezone()


def new_run_id() -> str:
    """6 lowercase hex characters."""
    return secrets.token_hex(3)


def default_operator() -> str:
    """$RFCOMP_OPERATOR, else the OS user name, else 'unknown'."""
    env = os.environ.get("RFCOMP_OPERATOR", "").strip()
    if env:
        return env
    try:
        return getpass.getuser() or "unknown"
    except Exception:  # noqa: BLE001 - no user database (containers)
        return "unknown"


def run_name(now: dt.datetime, tech: str, stem: str, run_id: str) -> str:
    """<YYYYMMDD-HHMMSS>_<tech>_<stem>_<run_id>, without doubling a tech prefix already in stem."""
    s = stem.lower()
    t = tech.lower()
    has_tech = s == t or s.startswith((f"{t}_", f"{t}-"))
    middle = stem if has_tech else f"{tech}_{stem}"
    return f"{now:%Y%m%d-%H%M%S}_{middle}_{run_id}"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def git_commit() -> str:
    """Short commit of the rfcomp source tree, or 'unknown' (not a checkout, git missing...)."""
    try:
        out = subprocess.run(
            ["git", "-C", str(Path(__file__).resolve().parent), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        return out.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _num(v: float | None) -> str:
    return "" if v is None else repr(float(v))


def write_checks_csv(path: Path, run_id: str, result: Result) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(CHECKS_COLUMNS)
        for c in result.checks:
            w.writerow(
                [
                    run_id,
                    c.label,
                    _num(c.value),
                    c.unit,
                    _num(c.limit),
                    _num(c.margin),
                    status(c),
                    c.cite,
                    str(c.review).lower(),
                    c.note or "",
                ]
            )


def write_trace_csv(path: Path, f: np.ndarray, a: np.ndarray) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["freq_MHz", "amp_dBm"])
        for x, y in zip(f.tolist(), a.tolist(), strict=True):
            w.writerow([repr(x), repr(y)])


def _log_row(run_dir: Path, run: dict[str, Any]) -> dict[str, Any]:
    row = {k: "" if run.get(k) is None else run[k] for k in LOG_COLUMNS}
    row["results_folder"] = str(run_dir.resolve())
    return row


_LOG_THREAD_LOCK = threading.Lock()
#: pyplot keeps global state: one plot at a time per process
PLOT_LOCK = threading.Lock()


@contextmanager
def log_lock(root: Path) -> Iterator[None]:
    """Exclusive lock for writing `root/runs_log.csv`, across threads and processes.

    Locks the root folder itself (flock on its descriptor), so no lock file is left behind. Where
    flock is not available (Windows) only threads of this process are serialised.
    """
    with _LOG_THREAD_LOCK:
        try:
            import fcntl
        except ImportError:  # pragma: no cover - Windows
            yield
            return
        fd = os.open(root, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def rebuild_log(root: Path) -> tuple[Path, int, list[str]]:
    """Rebuild `root/runs_log.csv` from every `<run>/<run>_run.json`, newest first.

    Writes a temp file and replaces the log, under `log_lock`. Returns (log path, rows, skipped
    folder notes).
    """
    with log_lock(root):
        return _rebuild_log(root)


def _rebuild_log(root: Path) -> tuple[Path, int, list[str]]:
    rows: list[dict[str, Any]] = []
    skipped: list[str] = []
    for d in sorted(root.iterdir()):
        if not d.is_dir() or d.name.startswith("."):
            continue
        if d.name == REPORTS_DIR and not (d / f"{d.name}_run.json").is_file():
            continue  # device reports (`rfcomp report`), not a run
        rj = d / f"{d.name}_run.json"
        if not rj.is_file():
            skipped.append(f"{d.name}: no {rj.name}")
            continue
        try:
            run = json.loads(rj.read_text(encoding="utf-8"))["run"]
        except (OSError, ValueError, KeyError, TypeError) as e:
            skipped.append(f"{d.name}: unreadable {rj.name} ({e})")
            continue
        rows.append(_log_row(d, run))
    rows.sort(key=lambda r: (str(r["timestamp_utc"]), str(r["run_name"])), reverse=True)
    path = root / LOG_NAME
    tmp = root / f".{LOG_NAME}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=LOG_COLUMNS)
            w.writeheader()
            w.writerows(rows)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return path, len(rows), skipped


def _read_log_file(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with open(path, newline="", encoding="utf-8") as fh:
        r = csv.DictReader(fh)
        rows = list(r)
        return list(r.fieldnames or []), rows


def read_log(root: Path) -> list[dict[str, str]]:
    """`root/runs_log.csv` rows with exactly LOG_COLUMNS ([] if there is no log).

    A log written by an older rfcomp (different header) is rebuilt from the run folders, under the
    log lock, and read again. If the root is read-only, the missing columns are filled with ""
    in memory instead (unknown columns are dropped).
    """
    path = root / LOG_NAME
    if not path.is_file():
        return []
    header, rows = _read_log_file(path)
    if header == LOG_COLUMNS:
        return rows
    old = len(header)
    try:
        rebuild_log(root)
        header, rows = _read_log_file(path)
        _log.warning(
            "Upgraded %s: old header (%d columns) rebuilt from the run folders.", path, old
        )
    except OSError as e:
        _log.warning(
            "Old %s header (%d columns), not rebuilt (%s); read with defaults.", path, old, e
        )
    if header == LOG_COLUMNS:
        return rows
    return [{k: r.get(k) or "" for k in LOG_COLUMNS} for r in rows]


def write_table_csv(path: Path, rows: list[dict[str, Any]], columns: list[str]) -> None:
    """A table of dict rows; floats at full precision, None as an empty cell."""

    def cell(v: Any) -> Any:
        if v is None:
            return ""
        if isinstance(v, bool):
            return str(v).lower()
        if isinstance(v, float):
            return repr(v)
        return v

    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(columns)
        for r in rows:
            w.writerow([cell(r.get(k)) for k in columns])


#: name suffix -> (columns, rows): extra CSV tables written into the run folder
Tables = dict[str, tuple[list[str], list[dict[str, Any]]]]
#: draws the run plot: (png path, final run metadata)
Plotter = Callable[[Path, RunMeta], None]


def _write_files(
    folder: Path,
    meta: RunMeta,
    result: Result,
    f: np.ndarray | None,
    a: np.ndarray | None,
    settings: dict[str, Any],
    plot: bool,
    tables: Tables | None = None,
    plotter: Plotter | None = None,
    inputs: dict[str, Path] | None = None,
) -> None:
    n = meta.run_name
    if inputs:
        (folder / INPUTS_DIR).mkdir()
        for name, src in inputs.items():
            shutil.copyfile(src, folder / INPUTS_DIR / name)
    write_checks_csv(folder / f"{n}_checks.csv", meta.run_id, result)
    if f is not None and a is not None:
        write_trace_csv(folder / f"{n}_trace_used.csv", f, a)
    for suffix, (cols, rows) in (tables or {}).items():
        write_table_csv(folder / f"{n}_{suffix}.csv", rows, cols)
    doc = as_json(result, {"run": asdict(meta), "settings": settings})
    (folder / f"{n}_run.json").write_text(
        json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    if plot and plotter is not None:
        with PLOT_LOCK:
            plotter(folder / f"{n}_plot.png", meta)
    elif plot and f is not None and a is not None:
        from rfcomp.reports.plot import plot_run  # matplotlib only when plotting

        with PLOT_LOCK:
            plot_run(
                folder / f"{n}_plot.png",
                f,
                a,
                result,
                title=f"{meta.tech.upper()} · {Path(meta.input_file).name}"
                + (f" · {meta.dut}" if meta.dut else ""),
                footer=f"{meta.run_name} · {meta.timestamp_local} · rfcomp {meta.rfcomp_version}"
                f" ({meta.git_commit}) · limits {meta.limits_version} · input {meta.input_file}",
            )


def write_run(
    root: Path,
    meta: RunMeta,
    result: Result,
    f: np.ndarray | None,
    a: np.ndarray | None,
    settings: dict[str, Any],
    *,
    now: dt.datetime,
    stem: str,
    name: str | None = None,
    plot: bool = True,
    tables: Tables | None = None,
    plotter: Plotter | None = None,
    inputs: dict[str, Path] | None = None,
) -> tuple[Path, RunMeta]:
    """Write a new run folder under `root` and return (folder, final metadata).

    `meta.run_name`, `run_id` and `results_folder` are filled in here. `inputs` (name -> file) are
    copied into `<run>/inputs/`. Files go into a hidden temp
    folder that is renamed into place when complete; an existing folder is never replaced. On a
    name clash a new run_id is drawn (a fixed `name` that already exists raises FileExistsError).
    """
    for _ in range(MAX_NAME_ATTEMPTS):
        rid = new_run_id()
        rname = name or run_name(now, meta.tech, stem, rid)
        final = root / rname
        if final.exists():
            if name:
                raise FileExistsError(f"{final} already exists")
            continue
        tmp = root / f"{TMP_PREFIX}{rname}"
        try:
            tmp.mkdir()
        except FileExistsError:
            continue
        m = replace(meta, run_name=rname, run_id=rid, results_folder=str(final.resolve()))
        try:
            _write_files(tmp, m, result, f, a, settings, plot, tables, plotter, inputs)
            if final.exists():  # appeared while writing
                shutil.rmtree(tmp)
                if name:
                    raise FileExistsError(f"{final} already exists")
                continue
            tmp.rename(final)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)  # only our own temp folder
            raise
        return final, m
    raise RuntimeError(f"could not find a free run name in {root}")
