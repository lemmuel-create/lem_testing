"""Device reports: one self-contained document per device under test (`rfcomp report`).

The report is built only from runs already in the results root: each run's `<run>_run.json`
(settings, checks with their stored result type), its plot PNG and, for co-location runs, its CSV
tables. Nothing is re-analysed. Results are shown with the type the run recorded (PASS, FAIL,
INFO, N/A, MEASURE, or any newer type by its name), so the report never upgrades a result.

HTML is the primary format: one file, plots base64-embedded, no network or external assets. The PDF
is rendered from the same HTML string by WeasyPrint (optional `pdf` extra).

The HTML is deterministic: the same runs and options give byte-identical HTML except for the
generation timestamp, which appears once, in the element matched by `GENERATED_RE`.

Output: `<root>/reports/<YYYYMMDD-HHMMSS>_<dut-slug>_<id>/` with `<name>.html`, `<name>.pdf` (if
requested) and `<name>_manifest.json`. Built in a hidden temp folder and renamed into place;
existing folders are never overwritten.
"""

from __future__ import annotations

import base64
import csv
import datetime as dt
import hashlib
import json
import re
import shutil
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from jinja2 import Environment, PackageLoader, StrictUndefined, select_autoescape

from rfcomp import __version__
from rfcomp.core.result import Check
from rfcomp.limits import load as load_limits
from rfcomp.reports import run_outputs as ro
from rfcomp.reports.console import DISCLAIMER, cells, fmt
from rfcomp.techs import REVIEW_SECTION

Format = Literal["html", "pdf", "both"]

#: the one element that differs between two builds from the same runs
GENERATED_RE = re.compile(r'<p class="generated" id="generated">.*?</p>')
#: result types rfcomp knows; anything else is rendered by its name and listed as an open item
KNOWN_STATUS = ("PASS", "FAIL", "INFO", "N/A", "MEASURE")
#: report order: trace techs first, then the co-location tools
TECH_ORDER = ("halow", "wifi24", "unii", "lte", "cbrs", "coloc-im", "coloc-mpe", "coloc-plan")
TECH_TITLE = {
    "halow": "HaLow (§15.247, 902–928 MHz)",
    "wifi24": "Wi-Fi 2.4 GHz (§15.247)",
    "unii": "Wi-Fi 5 GHz U-NII (§15.407)",
    "lte": "LTE (Parts 22, 24, 27)",
    "cbrs": "CBRS (Part 96)",
    "coloc-im": "Co-location: intermod and harmonics",
    "coloc-mpe": "Co-location: simultaneous-transmission RF exposure",
    "coloc-plan": "Co-location: certification path and test plan",
}
#: co-location CSV tables shown in the report: suffix -> heading
COLOC_TABLES = {
    "coloc-mpe": {"exposure": "Exposure per radio"},
    "coloc-plan": {"paths": "Certification path per radio", "plan": "Test matrix"},
}
VERDICT_OPEN = "PASS with items not evaluated or to measure"
MAX_NAME_ATTEMPTS = 20


class ReportError(ValueError):
    """Bad input (unknown DUT or run, bad dates, missing pdf extra...): exit code 2."""


@dataclass(frozen=True)
class Selection:
    dut: str
    since: dt.date | None = None
    until: dt.date | None = None
    runs: Sequence[str] = ()
    latest_only: bool = False


@dataclass(frozen=True)
class RunEntry:
    """One run folder: its run.json document, the hash of that file and the folder."""

    name: str
    folder: Path
    doc: dict[str, Any]
    json_sha256: str

    @property
    def run(self) -> dict[str, Any]:
        return self.doc["run"]

    @property
    def tech(self) -> str:
        return str(self.run.get("tech", ""))

    @property
    def checks(self) -> list[dict[str, Any]]:
        return list(self.doc.get("checks", []))

    @property
    def is_coloc(self) -> bool:
        return self.tech.startswith("coloc-")


@dataclass
class Report:
    html: str
    runs: list[RunEntry]
    verdict: str
    any_fail: bool
    counts: dict[str, int] = field(default_factory=dict)


# ------------------------------------------------------------------------------------ selection
def _date(r: dict[str, Any]) -> dt.date:
    return dt.date.fromisoformat(str(r.get("timestamp_local", ""))[:10])


def read_log(root: Path) -> list[dict[str, str]]:
    path = root / ro.LOG_NAME
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _load_entry(root: Path, name: str) -> RunEntry:
    folder = root / name
    rj = folder / f"{name}_run.json"
    try:
        raw = rj.read_bytes()
        doc = json.loads(raw.decode("utf-8"))
        doc["run"]["tech"]  # noqa: B018 - must be a run document
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise ReportError(f"run {name}: cannot read {rj} ({e}).") from e
    return RunEntry(name, folder, doc, hashlib.sha256(raw).hexdigest())


def band_channel(r: dict[str, Any]) -> str:
    """Band / channel text for the summary (and the --latest-only grouping)."""
    tech = r.get("tech", "")

    def mhz(v: Any) -> str:
        return f"{float(v):.3f}"

    lo, hi = r.get("channel_low_MHz"), r.get("channel_high_MHz")
    if tech == "wifi24" and r.get("channel") is not None:
        return f"channel {r['channel']}"
    if tech == "unii" and r.get("channel") is not None:
        bw = f", {float(r['bw_mhz']):g} MHz" if r.get("bw_mhz") is not None else ""
        return f"{r.get('sub_band', '')} channel {r['channel']}{bw}".strip()
    if tech in ("lte", "cbrs") and lo is not None and hi is not None:
        band = f"{r['band']} " if r.get("band") else ""
        return f"{band}{mhz(lo)}–{mhz(hi)} MHz"
    if str(tech).startswith("coloc-"):
        n = r.get("radios")
        return f"{Path(str(r.get('input_file', ''))).name}" + (f" ({n} radios)" if n else "")
    if r.get("center_MHz") is not None:
        return f"{float(r['center_MHz']):g} MHz"
    return "—"


def device_class(r: dict[str, Any]) -> str:
    return str(r.get("device_class") or r.get("use_condition") or "—")


def method_detector(r: dict[str, Any]) -> str:
    parts = []
    if r.get("method"):
        parts.append(f"{r['method']} method")
    if r.get("detector"):
        parts.append(f"{r['detector']} detector")
    return ", ".join(parts) or "—"


def group_key(e: RunEntry) -> tuple[str, str, str]:
    return (e.tech, band_channel(e.run), device_class(e.run))


def _order(e: RunEntry) -> tuple[int, str, str]:
    t = TECH_ORDER.index(e.tech) if e.tech in TECH_ORDER else len(TECH_ORDER)
    return (t, str(e.run.get("timestamp_utc", "")), e.name)


def select_runs(root: Path, sel: Selection) -> list[RunEntry]:
    """Runs of `sel.dut` from the runs log (rebuilt first if missing), in report order."""
    if not sel.dut.strip():
        raise ReportError("--dut is required (the product name given to `rfcomp analyze --dut`).")
    if sel.since and sel.until and sel.since > sel.until:
        raise ReportError(f"--since {sel.since} is after --until {sel.until}.")
    if not (root / ro.LOG_NAME).is_file():
        ro.rebuild_log(root)
    log = read_log(root)

    def in_range(r: dict[str, Any]) -> bool:
        d = _date(r)
        return (sel.since is None or d >= sel.since) and (sel.until is None or d <= sel.until)

    if sel.runs:
        by_name = {r["run_name"]: r for r in log}
        if any(n not in by_name for n in sel.runs):  # the log may predate the run: rebuild once
            ro.rebuild_log(root)
            by_name = {r["run_name"]: r for r in read_log(root)}
        rows = []
        for n in dict.fromkeys(sel.runs):
            r = by_name.get(n)
            if r is None:
                raise ReportError(f"run {n} not found in {root}.")
            if r["dut"] != sel.dut:
                raise ReportError(f"run {n} is for DUT {r['dut']!r}, not {sel.dut!r}.")
            if not in_range(r):
                raise ReportError(f"run {n} ({_date(r)}) is outside --since / --until.")
            rows.append(r)
    else:
        rows = [r for r in log if r["dut"] == sel.dut and in_range(r)]
        if not rows:
            duts = sorted({r["dut"] for r in log if r["dut"]})
            near = [d for d in duts if d.casefold() == sel.dut.casefold()]
            hint = f" Did you mean {near[0]!r}?" if near else ""
            known = f" DUTs in the log: {', '.join(repr(d) for d in duts)}." if duts else ""
            raise ReportError(
                f"no runs for DUT {sel.dut!r} in {root}"
                + (" in that date range." if sel.since or sel.until else ".")
                + hint
                + known
            )
    entries = [_load_entry(root, r["run_name"]) for r in rows]
    if sel.latest_only:
        newest: dict[tuple[str, str, str], RunEntry] = {}
        for e in entries:
            k = group_key(e)
            cur = newest.get(k)
            if cur is None or (str(e.run["timestamp_utc"]), e.name) > (
                str(cur.run["timestamp_utc"]),
                cur.name,
            ):
                newest[k] = e
        entries = list(newest.values())
    return sorted(entries, key=_order)


# ------------------------------------------------------------------------------------ rendering
def _status_class(s: str) -> str:
    return {"PASS": "pass", "FAIL": "fail", "INFO": "info", "N/A": "na", "MEASURE": "measure"}.get(
        s, "other"
    )


def _check_row(c: dict[str, Any]) -> dict[str, Any]:
    """One check as the CLI table shows it: value / limit / margin text, stored result type."""
    status = str(c.get("status", ""))
    try:
        value, limit, margin = cells(Check.model_validate(c))
    except (ValueError, KeyError, TypeError):  # a run.json from another rfcomp version
        unit = str(c.get("unit", ""))
        value, limit, margin = fmt(c.get("value"), unit), fmt(c.get("limit"), unit), "—"
    return {
        "label": str(c.get("label", "")) + (" [RF review]" if c.get("review") else ""),
        "value": value,
        "limit": limit,
        "margin": margin,
        "status": status,
        "cls": _status_class(status),
        "cite": str(c.get("cite", "")),
        "note": str(c.get("note") or ""),
    }


def _counts(checks: Iterable[dict[str, Any]]) -> dict[str, int]:
    out = {"FAIL": 0, "N/A": 0, "MEASURE": 0, "review": 0, "other": 0}
    for c in checks:
        s = str(c.get("status", ""))
        if s in ("FAIL", "N/A", "MEASURE"):
            out[s] += 1
        elif s not in KNOWN_STATUS:
            out["other"] += 1
        if c.get("review"):
            out["review"] += 1
    return out


def _overall_line(checks: list[dict[str, Any]], verdict: str) -> str:
    """The CLI's 'Overall:' line from the stored result types."""
    na = [str(c["label"]) for c in checks if c.get("status") == "N/A"]
    n_measure = sum(1 for c in checks if c.get("status") == "MEASURE")
    extra = []
    if n_measure:
        extra.append(f"{n_measure} product{'s' if n_measure != 1 else ''} to measure")
    if na:
        extra.append(f"not evaluated: {', '.join(na)}")
    return f"Overall: {verdict}" + (f" ({'; '.join(extra)})" if extra else "")


def _num(v: Any, spec: str, unit: str = "") -> str | None:
    if v is None or v == "":
        return None
    return f"{float(v):{spec}}{unit}"


def _settings_rows(e: RunEntry) -> list[tuple[str, str]]:
    """Header settings for one run: (label, text), only the ones that apply."""
    r, s = e.run, e.doc.get("settings", {}) or {}
    rows: list[tuple[str, str | None]] = [
        ("DUT", r.get("dut")),
        ("Run", r.get("run_name")),
        ("Date", r.get("timestamp_local")),
        ("Operator", r.get("operator")),
    ]
    if e.is_coloc:
        rows += [
            ("Radio list", r.get("input_file")),
            ("Radios", str(r["radios"]) if r.get("radios") is not None else None),
            ("Use", r.get("use_condition")),
            ("Separation to people", _num(r.get("separation_cm"), "g", " cm")),
            ("Antenna spacing", _num(r.get("antenna_spacing_cm"), "g", " cm")),
        ]
        if "harmonics" in s:
            rows.append(
                (
                    "Search",
                    f"harmonics to {s['harmonics']}, IM to {'5th' if s.get('im5') else '3rd'}"
                    f" order" + (f", {s['products']} products" if "products" in s else ""),
                )
            )
        if "mains" in s:
            rows.append(("Mains powered", "yes" if s["mains"] else "no"))
        if "colocated" in s:
            rows.append(("Co-located (KDB 447498)", "yes" if s["colocated"] else "no"))
    else:
        span = None
        if r.get("span_start_MHz") is not None and r.get("span_stop_MHz") is not None:
            span = (
                f"{r.get('points')} points, {float(r['span_start_MHz']):.4f}–"
                f"{float(r['span_stop_MHz']):.4f} MHz"
            )
        offset = None
        if r.get("offset_dB") is not None:
            src = r.get("offset_source") or "—"
            if r.get("offset_file"):
                src += f": {r['offset_file']}"
                if s.get("offsetAtMHz") is not None:
                    src += f" at {float(s['offsetAtMHz']):.3f} MHz"
            offset = f"{float(r['offset_dB']):.2f} dB (source: {src})"
        rbw = None
        if r.get("rbw_kHz") is not None:
            rbw = f"{float(r['rbw_kHz']):g} kHz (source: {r.get('rbw_source') or '—'})"
        rows += [
            ("Trace", r.get("input_file")),
            ("Span", span),
            ("RBW", rbw),
            ("Offset", offset),
            ("Antenna gain", _num(r.get("antenna_gain_dBi"), "g", " dBi")),
            ("Method / detector", method_detector(r)),
            ("Band / channel", band_channel(r)),
            ("Device class", r.get("device_class")),
            ("Channel bandwidth", _num(r.get("bw_mhz"), "g", " MHz")),
            ("Centre", _num(r.get("center_MHz"), "g", " MHz")),
            ("Measured 6 dB centre", _num(s.get("measuredCenterMHz"), ".4f", " MHz")),
            ("PAPR", _num(r.get("papr_db"), "g", " dB")),
            ("EIRP above 30°", _num(r.get("eirp_above_30deg_dBm"), "g", " dBm")),
            ("Second trace", r.get("second_trace_file")),
            ("GNSS trace", r.get("gnss_trace_file")),
            ("GNSS antenna gain", _num(r.get("gnss_antenna_gain_dBi"), "g", " dBi")),
        ]
    rows.append(("Notes", r.get("notes")))
    return [(k, str(v)) for k, v in rows if v not in (None, "")]


def _review_banner(e: RunEntry) -> str | None:
    if e.is_coloc:
        return (
            "In RF review: the co-location tools and the RF exposure limits await RF engineer "
            "sign-off (pre-compliance use only)."
        )
    section = REVIEW_SECTION.get(e.tech)
    if section is None:
        return None
    meta = load_limits().section_meta(section)
    if meta.review:
        return (
            f"In RF review: {meta.title} limits await RF engineer sign-off "
            "(pre-compliance use only)."
        )
    return None


def _cell(v: str) -> str:
    """A CSV cell for display: floats to 4 decimals (≤ 0.0001 dB / ratio), text as is."""
    if re.fullmatch(r"-?\d+\.\d+(e-?\d+)?|-?\d+e-?\d+", v):
        return f"{float(v):.4f}"
    return v


def _tables(e: RunEntry) -> list[dict[str, Any]]:
    out = []
    for suffix, heading in COLOC_TABLES.get(e.tech, {}).items():
        path = e.folder / f"{e.name}_{suffix}.csv"
        if not path.is_file():
            out.append({"heading": heading, "missing": path.name, "cols": [], "rows": []})
            continue
        with open(path, newline="", encoding="utf-8") as fh:
            rows = list(csv.reader(fh))
        cols, body = (rows[0], rows[1:]) if rows else ([], [])
        out.append(
            {
                "heading": heading,
                "missing": None,
                "cols": [c.replace("_", " ") for c in cols],
                "rows": [[_cell(x) for x in row] for row in body],
            }
        )
    return out


def _plot(e: RunEntry) -> str | None:
    png = e.folder / f"{e.name}_plot.png"
    if not png.is_file():
        return None
    return "data:image/png;base64," + base64.b64encode(png.read_bytes()).decode("ascii")


def _inputs(e: RunEntry) -> list[tuple[str, str, str]]:
    """(role, file, SHA-256) for every input file the run recorded."""
    r = e.run
    pairs = [
        ("Radio list" if e.is_coloc else "Trace", "input_file", "input_sha256"),
        ("Offset file", "offset_file", "offset_file_sha256"),
        ("Second trace", "second_trace_file", "second_trace_sha256"),
        ("GNSS trace", "gnss_trace_file", "gnss_trace_sha256"),
    ]
    return [(role, str(r[f]), str(r.get(h) or "—")) for role, f, h in pairs if r.get(f)]


def _distinct(values: Iterable[Any]) -> str:
    return ", ".join(sorted({str(v) for v in values if v not in (None, "")})) or "—"


def _overall(counts: dict[str, int], any_fail: bool) -> str:
    if any_fail:
        return "FAIL"
    if counts["N/A"] or counts["MEASURE"] or counts["other"]:
        return VERDICT_OPEN
    return "PASS"


def build(
    entries: list[RunEntry],
    sel: Selection,
    *,
    title: str,
    prepared_by: str,
    generated: dt.datetime,
) -> Report:
    """The report HTML for `entries` (already in report order)."""
    if not entries:
        raise ReportError("no runs to report.")
    runs_view = []
    actions: dict[str, list[dict[str, Any]]] = {
        "FAIL": [],
        "N/A": [],
        "MEASURE": [],
        "review": [],
        "other": [],
    }
    totals = {"FAIL": 0, "N/A": 0, "MEASURE": 0, "review": 0, "other": 0}
    any_fail = False
    for i, e in enumerate(entries, start=1):
        checks = e.checks
        counts = _counts(checks)
        for k, v in counts.items():
            totals[k] += v
        run_fail = counts["FAIL"] > 0 or e.run.get("verdict") == "FAIL"
        any_fail = any_fail or run_fail
        anchor = f"run-{i}"
        for c in checks:
            row = {**_check_row(c), "run": e.name, "anchor": anchor, "n": i, "tech": e.tech}
            s = row["status"]
            if s in ("FAIL", "N/A", "MEASURE"):
                actions[s].append(row)
            elif s not in KNOWN_STATUS:
                actions["other"].append(row)
            if c.get("review"):
                actions["review"].append(row)
        verdict = str(e.run.get("verdict") or e.doc.get("verdict") or "")
        runs_view.append(
            {
                "n": i,
                "anchor": anchor,
                "name": e.name,
                "tech": e.tech,
                "tech_title": TECH_TITLE.get(e.tech, e.tech),
                "coloc": e.is_coloc,
                "band": band_channel(e.run),
                "cls": device_class(e.run),
                "method": method_detector(e.run),
                "verdict": verdict,
                "verdict_cls": _status_class(verdict),
                "counts": counts,
                "settings": _settings_rows(e),
                "banner": _review_banner(e),
                "checks": [_check_row(c) for c in checks],
                "overall": _overall_line(checks, verdict),
                "plot": _plot(e),
                "tables": _tables(e),
                "inputs": _inputs(e),
                "run": e.run,
                "json_name": f"{e.name}_run.json",
                "json_sha256": e.json_sha256,
            }
        )
    dates = sorted(_date(e.run) for e in entries)
    lo = sel.since or dates[0]
    hi = sel.until or dates[-1]
    overall = _overall(totals, any_fail)
    env = Environment(
        loader=PackageLoader("rfcomp.reports", "templates"),
        autoescape=select_autoescape(["html", "j2"]),
        undefined=StrictUndefined,
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    html = env.get_template("device_report.html.j2").render(
        title=title,
        dut=sel.dut,
        date_range=f"{lo:%Y-%m-%d} to {hi:%Y-%m-%d}",
        prepared_by=prepared_by,
        version=__version__,
        commit=ro.git_commit(),
        limits_versions=_distinct(e.run.get("limits_version") for e in entries),
        run_versions=_distinct(
            f"{e.run.get('rfcomp_version')} ({e.run.get('git_commit')})" for e in entries
        ),
        generated=generated.isoformat(timespec="seconds"),
        overall=overall,
        overall_cls="fail" if overall == "FAIL" else "pass" if overall == "PASS" else "open",
        totals=totals,
        n_runs=len(entries),
        latest_only=sel.latest_only,
        trace_runs=[r for r in runs_view if not r["coloc"]],
        coloc_runs=[r for r in runs_view if r["coloc"]],
        runs=runs_view,
        actions=actions,
        disclaimer=DISCLAIMER,
    )
    return Report(html=html, runs=entries, verdict=overall, any_fail=any_fail, counts=totals)


# ------------------------------------------------------------------------------------- output
def pdf_available() -> bool:
    """WeasyPrint importable with its system libraries (Pango) present."""
    try:
        import weasyprint  # noqa: F401
    except (ImportError, OSError):
        return False
    return True


PDF_MISSING = (
    "PDF output needs the optional 'pdf' extra (WeasyPrint): run `uv sync --extra pdf` "
    "(or `pip install 'rfcomp[pdf]'`), plus Pango on Linux. HTML output works without it."
)


def write_pdf(html: str, path: Path) -> None:
    from weasyprint import HTML

    HTML(string=html).write_pdf(path)


def slug(text: str, limit: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:limit].rstrip("-") or "dut"


def write_report(
    root: Path,
    report: Report,
    sel: Selection,
    *,
    fmt_: Format,
    now: dt.datetime,
) -> tuple[Path, str]:
    """Write `<root>/reports/<stamp>_<slug>_<id>/`; returns (folder, name). Never overwrites."""
    base = root / ro.REPORTS_DIR
    base.mkdir(parents=True, exist_ok=True)
    for _ in range(MAX_NAME_ATTEMPTS):
        rid = ro.new_run_id()
        name = f"{now:%Y%m%d-%H%M%S}_{slug(sel.dut)}_{rid}"
        final = base / name
        tmp = base / f"{ro.TMP_PREFIX}{name}"
        if final.exists():
            continue
        try:
            tmp.mkdir()
        except FileExistsError:
            continue
        try:
            files: dict[str, str] = {}
            html_path = tmp / f"{name}.html"
            html_path.write_text(report.html, encoding="utf-8")
            files[html_path.name] = ro.sha256_file(html_path)
            if fmt_ in ("pdf", "both"):
                pdf_path = tmp / f"{name}.pdf"
                write_pdf(report.html, pdf_path)
                files[pdf_path.name] = ro.sha256_file(pdf_path)
            manifest = {
                "report": name,
                "report_id": rid,
                "generated": now.isoformat(timespec="seconds"),
                "dut": sel.dut,
                "selection": {
                    "since": sel.since.isoformat() if sel.since else None,
                    "until": sel.until.isoformat() if sel.until else None,
                    "runs": list(sel.runs),
                    "latest_only": sel.latest_only,
                },
                "format": fmt_,
                "verdict": report.verdict,
                "rfcomp_version": __version__,
                "git_commit": ro.git_commit(),
                "files": files,
                "runs": [
                    {
                        "run_name": e.name,
                        "run_json": f"{e.name}_run.json",
                        "sha256": e.json_sha256,
                    }
                    for e in report.runs
                ],
            }
            (tmp / f"{name}_manifest.json").write_text(
                json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
            if final.exists():
                shutil.rmtree(tmp)
                continue
            tmp.rename(final)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)  # only our own temp folder
            raise
        return final, name
    raise RuntimeError(f"could not find a free report name in {base}")
