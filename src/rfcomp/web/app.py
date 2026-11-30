"""The dashboard: FastAPI + Jinja2 server-rendered pages over one results root.

Office network only, no login. Every page carries the banner below. Analyses run in a worker
thread through the same service functions as the CLI (`rfcomp.api`), so runs, files, the runs
log and reports are the same whichever made them.
"""

from __future__ import annotations

import csv
import datetime as dt
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, PackageLoader, StrictUndefined, select_autoescape
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData, UploadFile

from rfcomp import __version__, api
from rfcomp.api.models import (
    TECH_TITLE,
    AnalyzeInput,
    ReportFormat,
    ReportInput,
    RunOptions,
    Tech,
)
from rfcomp.api.report import parse_date
from rfcomp.limits import load as load_limits
from rfcomp.reports import device_report as dr
from rfcomp.reports import run_outputs as ro
from rfcomp.reports.console import DISCLAIMER
from rfcomp.techs import REVIEW_SECTION
from rfcomp.web import forms, views
from rfcomp.web.settings import WebSettings
from rfcomp.web.uploads import (
    BODY_SLACK,
    RADIO_EXTS,
    TRACE_EXTS,
    VNA_EXTS,
    BodyLimit,
    UploadTooLarge,
    mb,
    save_upload,
    staging,
)

BANNER = "Pre-compliance reference, not legal advice. Office network only."
OPERATOR_COOKIE = "rfcomp_operator"
COLOC_CMDS = {
    "im": "Intermod and harmonics (coloc im)",
    "mpe": "RF exposure, simultaneous transmission (coloc mpe)",
    "plan": "Certification path and test plan (coloc plan)",
}
COLOC_FN = {"im": api.coloc_im, "mpe": api.coloc_mpe, "plan": api.coloc_plan}
UPLOAD_KINDS = {
    "trace": (TRACE_EXTS, False),
    "vna": (VNA_EXTS, True),
    "radios": (RADIO_EXTS, True),
}
PAGE_CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
    "frame-src 'self'; form-action 'self'; base-uri 'none'; object-src 'none'"
)
#: generated report HTML: inline styles and embedded plots only, sandboxed
REPORT_CSP = "default-src 'none'; img-src data:; style-src 'unsafe-inline'; sandbox"


def _env() -> Environment:
    env = Environment(
        loader=PackageLoader("rfcomp.web", "templates"),
        autoescape=select_autoescape(["html", "j2"]),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.globals.update(
        banner=BANNER,
        disclaimer=DISCLAIMER,
        version=__version__,
        tech_title=TECH_TITLE,
        coloc_cmds=COLOC_CMDS,
        techs=[t.value for t in Tech],
    )
    env.filters["q"] = lambda s: quote(str(s), safe="")
    return env


def _git_commit() -> str:
    return ro.git_commit()


def create_app(settings: WebSettings | None = None) -> FastAPI:
    settings = settings or WebSettings.from_env()
    root = settings.root
    env = _env()
    app = FastAPI(title="rfcomp dashboard", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.mount(
        "/static",
        StaticFiles(packages=[("rfcomp.web", "static")]),
        name="static",
    )

    @app.middleware("http")
    async def headers(request: Request, call_next: Any) -> Response:
        resp: Response = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        if resp.headers.get("content-type", "").startswith("text/html"):
            resp.headers.setdefault("Content-Security-Policy", PAGE_CSP)
        return resp

    def render(request: Request, template: str, status: int = 200, **ctx: Any) -> HTMLResponse:
        html = env.get_template(template).render(
            request_path=request.url.path, root=str(root), **ctx
        )
        return HTMLResponse(html, status_code=status)

    def operator_of(request: Request) -> str:
        return unquote(request.cookies.get(OPERATOR_COOKIE, ""))

    def clean(msg: str, stage: Path | None) -> str:
        if stage is not None:
            msg = msg.replace(f"{stage}{os.sep}", "").replace(str(stage), "")
        return msg

    def redirect(url: str, operator: str | None = None) -> RedirectResponse:
        resp = RedirectResponse(url, status_code=303)
        if operator:
            resp.set_cookie(
                OPERATOR_COOKIE,
                quote(operator, safe=""),
                max_age=365 * 24 * 3600,
                samesite="strict",
                httponly=True,
            )
        return resp

    async def read_form(request: Request) -> FormData:
        return await request.form(max_files=10, max_fields=200, max_part_size=1024 * 1024)

    def text_fields(form: FormData) -> dict[str, str]:
        return {k: v for k, v in form.multi_items() if isinstance(v, str)}

    def upload(form: FormData, name: str) -> UploadFile | None:
        v = form.get(name)
        if isinstance(v, UploadFile) and (v.filename or "").strip():
            return v
        return None

    async def stage_file(
        form: FormData, name: str, kind: str, label: str, stage: Path, taken: set[str]
    ) -> Path | None:
        up = upload(form, name)
        if up is None:
            return None
        exts, utf8 = UPLOAD_KINDS[kind]
        return await save_upload(
            up,
            stage,
            label=label,
            exts=exts,
            max_bytes=settings.max_upload_bytes,
            utf8=utf8,
            taken=taken,
        )

    def log_rows() -> list[dict[str, str]]:
        try:
            return views.read_log(root)
        except (OSError, ValueError, csv.Error):
            return []

    # ----------------------------------------------------------------------------- home
    @app.get("/", response_class=HTMLResponse)
    async def home(request: Request) -> HTMLResponse:
        rows = log_rows()
        return render(
            request,
            "home.html.j2",
            latest=rows[:10],
            n_runs=len(rows),
            counts=views.verdict_counts(rows),
            n_reports=len(views.list_reports(root)),
        )

    # -------------------------------------------------------------------------- analyze
    def tech_banner(tech: Tech) -> str | None:
        meta = load_limits().section_meta(REVIEW_SECTION[tech])
        if meta.review:
            return (
                f"In RF review: {meta.title} limits await RF engineer sign-off "
                "(pre-compliance use only)."
            )
        return None

    def analyze_page(
        request: Request,
        tech: Tech | None,
        *,
        values: dict[str, str] | None = None,
        error: str | None = None,
        status: int = 200,
    ) -> HTMLResponse:
        rows = log_rows()
        values = values or {}
        values.setdefault("operator", operator_of(request))
        return render(
            request,
            "analyze.html.j2",
            status=status,
            tech=tech.value if tech else "",
            fields=forms.analyze_fields(tech) if tech else [],
            banner_review=tech_banner(tech) if tech else None,
            values=values,
            error=error,
            duts=views.duts(rows),
            max_upload=mb(settings.max_upload_bytes),
        )

    @app.get("/analyze", response_class=HTMLResponse)
    async def analyze_form(request: Request, tech: str = "") -> HTMLResponse:
        t = Tech(tech) if tech in Tech.__members__ else None
        return analyze_page(request, t)

    @app.post("/analyze")
    async def analyze_run(request: Request) -> Response:
        form = await read_form(request)
        values = text_fields(form)
        tech_s = values.get("tech", "")
        if tech_s not in Tech.__members__:
            return analyze_page(request, None, error="Choose a technology (--tech).", status=400)
        tech = Tech(tech_s)
        fields = forms.analyze_fields(tech)
        operator = values.get("operator", "").strip()
        stage: Path | None = None
        try:
            if not operator:
                raise api.InputError("Operator is required (who ran the measurement).")
            if upload(form, "trace") is None:
                raise api.InputError("Missing argument 'TRACE'.")
            parsed = forms.parse_values(fields, AnalyzeInput, values)
            with staging(root) as stage:
                taken: set[str] = set()
                for ff in fields:
                    if ff.kind != "file":
                        continue
                    p = await stage_file(
                        form, ff.name, forms.FILE_KINDS[ff.name], ff.label, stage, taken
                    )
                    if p is not None:
                        parsed[ff.name] = p
                inp = forms.validate(AnalyzeInput, {**parsed, "tech": tech}, fields)
                opts = RunOptions(
                    out=root,
                    operator=operator,
                    dut=values.get("dut", "").strip(),
                    notes=values.get("notes", "").strip(),
                    keep_inputs=True,
                )
                outcome = await run_in_threadpool(api.analyze, inp, opts)
        except api.InputError as e:
            msg = e.message if not e.param_hint else f"Invalid value for '{e.param_hint}': {e}"
            return analyze_page(request, tech, values=values, error=clean(msg, stage), status=400)
        except UploadTooLarge as e:
            return analyze_page(request, tech, values=values, error=str(e), status=413)
        return redirect(f"/runs/{quote(outcome.run_dir.name)}", operator)

    # ---------------------------------------------------------------------------- coloc
    def coloc_page(
        request: Request,
        cmd: str,
        *,
        values: dict[str, str] | None = None,
        error: str | None = None,
        status: int = 200,
    ) -> HTMLResponse:
        rows = log_rows()
        values = values or {}
        values.setdefault("operator", operator_of(request))
        return render(
            request,
            "coloc.html.j2",
            status=status,
            cmd=cmd,
            fields=forms.coloc_fields(cmd) if cmd else [],
            saved=views.saved_radio_lists(root, rows),
            values=values,
            error=error,
            duts=views.duts(rows),
            max_upload=mb(settings.max_upload_bytes),
        )

    @app.get("/coloc", response_class=HTMLResponse)
    async def coloc_form(request: Request, cmd: str = "") -> HTMLResponse:
        return coloc_page(request, cmd if cmd in COLOC_CMDS else "")

    @app.post("/coloc")
    async def coloc_run(request: Request) -> Response:
        form = await read_form(request)
        values = text_fields(form)
        cmd = values.get("cmd", "")
        if cmd not in COLOC_CMDS:
            return coloc_page(request, "", error="Choose im, mpe or plan.", status=400)
        model = forms.COLOC_MODELS[cmd]
        fields = forms.coloc_fields(cmd)
        operator = values.get("operator", "").strip()
        stage: Path | None = None
        try:
            if not operator:
                raise api.InputError("Operator is required (who ran the analysis).")
            parsed = forms.parse_values(fields, model, values)
            saved = values.get("saved", "").strip()
            with staging(root) as stage:
                path = await stage_file(form, "radios_file", "radios", "RADIOS_FILE", stage, set())
                if path is None and saved:
                    run_name, _, rel = saved.partition("/")
                    try:
                        src = views.run_file(root, run_name, rel)
                    except views.NotFound:
                        raise api.InputError(f"saved radio list {saved!r} not found.") from None
                    path = stage / src.name
                    shutil.copyfile(src, path)
                if path is None:
                    raise api.InputError(
                        "Missing argument 'RADIOS_FILE': upload a radio list or pick a saved one."
                    )
                inp = forms.validate(model, {**parsed, "radios_file": path}, fields)
                opts = RunOptions(
                    out=root,
                    operator=operator,
                    dut=values.get("dut", "").strip(),
                    notes=values.get("notes", "").strip(),
                    keep_inputs=True,
                )
                outcome = await run_in_threadpool(COLOC_FN[cmd], inp, opts)
        except api.InputError as e:
            return coloc_page(
                request, cmd, values=values, error=clean(e.message, stage), status=400
            )
        except UploadTooLarge as e:
            return coloc_page(request, cmd, values=values, error=str(e), status=413)
        return redirect(f"/runs/{quote(outcome.run_dir.name)}", operator)

    # ----------------------------------------------------------------------------- runs
    @app.get("/runs/{name}", response_class=HTMLResponse)
    async def run_page(request: Request, name: str) -> HTMLResponse:
        try:
            v = views.run_view(root, name)
        except views.NotFound:
            return render(request, "not_found.html.j2", status=404, what=f"run {name}")
        return render(request, "run.html.j2", v=v)

    @app.get("/runs/{name}/files/{rel:path}")
    async def run_file(request: Request, name: str, rel: str) -> Response:
        try:
            p = views.run_file(root, name, rel)
        except views.NotFound:
            return render(request, "not_found.html.j2", status=404, what=f"file {rel}")
        inline = p.suffix.lower() == ".png" and request.query_params.get("download") is None
        return FileResponse(
            p,
            filename=p.name,
            content_disposition_type="inline" if inline else "attachment",
        )

    # -------------------------------------------------------------------------- history
    @app.get("/history", response_class=HTMLResponse)
    async def history(
        request: Request,
        dut: str = "",
        tech: str = "",
        verdict: str = "",
        since: str = "",
        until: str = "",
        page: int = 1,
        rebuilt: str = "",
    ) -> HTMLResponse:
        error = None
        f = views.HistoryFilter(dut=dut, tech=tech, verdict=verdict, page=max(1, page))
        try:
            f.since = parse_date("since", since or None)
            f.until = parse_date("until", until or None)
        except api.InputError as e:
            error = e.message
        rows = log_rows()
        sel = views.filter_rows(rows, f)
        pages = max(1, -(-len(sel) // views.PAGE_SIZE))
        f.page = min(f.page, pages)
        start = (f.page - 1) * views.PAGE_SIZE
        return render(
            request,
            "history.html.j2",
            status=400 if error else 200,
            rows=sel[start : start + views.PAGE_SIZE],
            n=len(sel),
            n_all=len(rows),
            f=f,
            pages=pages,
            duts=views.duts(rows),
            verdicts=sorted({r.get("verdict", "") for r in rows if r.get("verdict")}),
            error=error,
            rebuilt=rebuilt,
        )

    @app.post("/history/rebuild")
    async def history_rebuild(request: Request) -> Response:
        try:
            _, n, skipped = await run_in_threadpool(api.rebuild_log, root)
        except (api.InputError, OSError) as e:
            return render(
                request,
                "history.html.j2",
                status=500 if isinstance(e, OSError) else 400,
                rows=[],
                n=0,
                n_all=0,
                f=views.HistoryFilter(),
                pages=1,
                duts=[],
                verdicts=[],
                error=f"could not rebuild the runs log: {e}",
                rebuilt="",
            )
        note = f"Rebuilt runs_log.csv: {n} run{'s' if n != 1 else ''}"
        if skipped:
            note += f"; skipped {len(skipped)}: " + "; ".join(skipped)
        return redirect(f"/history?rebuilt={quote(note)}")

    # -------------------------------------------------------------------------- reports
    def reports_page(
        request: Request,
        *,
        values: dict[str, str] | None = None,
        error: str | None = None,
        status: int = 200,
    ) -> HTMLResponse:
        rows = log_rows()
        values = values or {}
        values.setdefault("prepared_by", operator_of(request))
        values.setdefault("fmt", "html")
        return render(
            request,
            "reports.html.j2",
            status=status,
            reports=views.list_reports(root),
            duts=views.duts(rows),
            values=values,
            error=error,
            pdf=dr.pdf_available(),
        )

    @app.get("/reports", response_class=HTMLResponse)
    async def reports(request: Request, dut: str = "") -> HTMLResponse:
        return reports_page(request, values={"dut": dut} if dut else None)

    @app.post("/reports")
    async def reports_build(request: Request) -> Response:
        form = await read_form(request)
        values = text_fields(form)
        try:
            fmt_s = values.get("fmt") or "html"
            if fmt_s not in ReportFormat.__members__:
                raise api.InputError(f"Invalid value for '--format': {fmt_s!r}.")
            runs = tuple(x.strip() for x in values.get("runs", "").split() if x.strip())
            inp = ReportInput(
                dut=values.get("dut", "").strip(),
                since=values.get("since", "").strip() or None,
                until=values.get("until", "").strip() or None,
                runs=runs,
                latest_only=values.get("latest_only") in ("on", "true", "1", "yes"),
                fmt=ReportFormat(fmt_s),
                out=root,
                title=values.get("title", "").strip() or None,
                prepared_by=values.get("prepared_by", "").strip() or None,
            )
            res = await run_in_threadpool(api.build_report, inp)
        except api.InputError as e:
            return reports_page(request, values=values, error=e.message, status=400)
        return redirect(f"/reports/{quote(res.name)}", values.get("prepared_by", "").strip())

    @app.get("/reports/{name}", response_class=HTMLResponse)
    async def report_page(request: Request, name: str) -> HTMLResponse:
        try:
            folder = views.report_folder(root, name)
        except views.NotFound:
            return render(request, "not_found.html.j2", status=404, what=f"report {name}")
        m = views.manifest(folder)
        totals = {"FAIL": 0, "N/A": 0, "MEASURE": 0, "review": 0, "other": 0}
        missing = []
        for r in m.get("runs", []):
            try:
                e = dr._load_entry(root, views.run_folder(root, r["run_name"]).name)
            except (views.NotFound, dr.ReportError, KeyError):
                missing.append(str(r.get("run_name")))
                continue
            for k, v in dr._counts(e.checks).items():
                totals[k] += v
        files = sorted(p.name for p in folder.iterdir() if p.is_file())
        return render(
            request,
            "report.html.j2",
            name=name,
            m=m,
            totals=totals,
            missing=missing,
            files=files,
            html_name=f"{name}.html" if f"{name}.html" in files else None,
        )

    @app.get("/reports/{name}/files/{fname}")
    async def report_file(request: Request, name: str, fname: str) -> Response:
        try:
            p = views.report_file(root, name, fname)
        except views.NotFound:
            return render(request, "not_found.html.j2", status=404, what=f"file {fname}")
        view = request.query_params.get("view") is not None and p.suffix == ".html"
        resp = FileResponse(
            p,
            filename=p.name,
            content_disposition_type="inline" if view else "attachment",
        )
        if p.suffix == ".html":
            resp.headers["Content-Security-Policy"] = REPORT_CSP
        return resp

    # -------------------------------------------------------------------------- healthz
    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        writable = False
        try:
            with tempfile.NamedTemporaryFile(dir=root, prefix=f"{ro.TMP_PREFIX}healthz-"):
                writable = True
        except OSError:
            writable = False
        return JSONResponse(
            {
                "status": "ok",
                "version": __version__,
                "commit": _git_commit(),
                "limits_version": load_limits().version,
                "results_root": str(root),
                "writable": writable,
                "max_upload_mb": settings.max_upload_bytes / (1024 * 1024),
                "pdf": dr.pdf_available(),
                "time": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            }
        )

    @app.exception_handler(404)
    async def not_found(request: Request, exc: Exception) -> HTMLResponse:
        return render(request, "not_found.html.j2", status=404, what=request.url.path)

    return BodyLimitApp(app, settings.max_upload_bytes + BODY_SLACK)


class BodyLimitApp(BodyLimit):
    """The FastAPI app behind the request-size limit (attribute access passes through)."""

    def __getattr__(self, name: str) -> Any:
        return getattr(self.app, name)
