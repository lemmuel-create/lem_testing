"""Helpers for the dashboard tests: the example runs, and posting them through the web forms."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from rfcomp.api.models import AnalyzeInput, ColocImInput, ColocMpeInput, ColocPlanInput
from rfcomp.web import create_app
from rfcomp.web.settings import WebSettings

REPO = Path(__file__).resolve().parents[1]
DUT = "Specter sensor (example)"


def example_runs() -> list[list[str]]:
    """The 13 example runs (CLI arguments) of examples/report/build_example_report.py."""
    path = REPO / "examples" / "report" / "build_example_report.py"
    spec = importlib.util.spec_from_file_location("build_example_report", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return [list(r) for r in mod.RUNS]


def client(root: Path, **kw: Any) -> TestClient:
    return TestClient(create_app(WebSettings(root=root, **kw)))


def _flag_map(model: Any) -> dict[str, str]:
    return {
        f.json_schema_extra["flag"]: n  # type: ignore[index]
        for n, f in model.model_fields.items()
        if f.json_schema_extra
    }


COLOC_MODELS = {"im": ColocImInput, "mpe": ColocMpeInput, "plan": ColocPlanInput}


def cli_to_form(args: list[str]) -> tuple[str, dict[str, str], dict[str, Path]]:
    """CLI arguments -> (endpoint, form fields, files) for the same run through the web."""
    if args[0] == "analyze":
        url, model, data = "/analyze", AnalyzeInput, {}
        files = {"trace": REPO / args[1]}
        rest = args[2:]
    else:
        assert args[0] == "coloc"
        url, model, data = "/coloc", COLOC_MODELS[args[1]], {"cmd": args[1]}
        files = {"radios_file": REPO / args[2]}
        rest = args[3:]
    fmap = _flag_map(model)
    i = 0
    while i < len(rest):
        k = rest[i]
        if k in ("--mains", "--no-mains"):
            data["mains"] = "yes" if k == "--mains" else "no"
            i += 1
            continue
        name = fmap[k] if k in fmap else k.lstrip("-").replace("-", "_")
        if (
            model.model_fields.get(name) is not None
            and (
                model.model_fields[name].json_schema_extra or {}  # type: ignore[union-attr]
            ).get("kind")
            == "bool"
        ):
            data[name] = "on"
            i += 1
            continue
        if (model.model_fields.get(name) is not None) and (
            model.model_fields[name].json_schema_extra or {}  # type: ignore[union-attr]
        ).get("kind") == "file":
            files[name] = REPO / rest[i + 1]
        else:
            data[name] = rest[i + 1]
        i += 2
    return url, data, files


def post_run(
    c: TestClient,
    args: list[str],
    *,
    operator: str = "web",
    dut: str = DUT,
    follow: bool = False,
) -> Any:
    url, data, files = cli_to_form(args)
    data = {**data, "operator": operator, "dut": dut}
    up = {k: (p.name, p.read_bytes(), "text/plain") for k, p in files.items()}
    return c.post(url, data=data, files=up, follow_redirects=follow)


def run_name_from(resp: Any) -> str:
    assert resp.status_code == 303, resp.text[:2000]
    return resp.headers["location"].rsplit("/", 1)[1]
