"""Fill a results root with the 13 example runs, for dashboard demos.

The runs are the ones in examples/report/build_example_report.py (HaLow, CBRS, Wi-Fi 2.4 GHz and
U-NII, LTE, co-location im / mpe / plan), all under DUT "Specter sensor (example)". They go through
the same service functions the dashboard calls, so each run folder keeps its input files in
`inputs/` as a dashboard upload would. One device report is built at the end.

From the repository root:

    uv run python examples/dashboard/seed_example_root.py            # new temp root, path printed
    uv run python examples/dashboard/seed_example_root.py --out DIR  # an empty or new folder
    uv run python examples/dashboard/seed_example_root.py --serve    # then open the dashboard

Your real results folder (~/rfcomp-results) is not touched unless you pass it as --out.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from rfcomp import api
from rfcomp.api import models as m

REPO = Path(__file__).resolve().parents[2]
DUT = "Specter sensor (example)"
OPERATOR = "example"


def example_runs() -> list[list[str]]:
    path = REPO / "examples" / "report" / "build_example_report.py"
    spec = importlib.util.spec_from_file_location("build_example_report", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return [list(r) for r in mod.RUNS]


def _values(model: Any, args: list[str]) -> dict[str, Any]:
    """CLI options -> model fields (by each field's flag)."""
    by_flag = {
        f.json_schema_extra["flag"]: (n, f.json_schema_extra["kind"])
        for n, f in model.model_fields.items()
        if f.json_schema_extra
    }
    out: dict[str, Any] = {}
    i = 0
    while i < len(args):
        name, kind = by_flag[args[i]]
        if kind == "bool":
            out[name], i = True, i + 1
            continue
        out[name] = REPO / args[i + 1] if kind == "file" else args[i + 1]
        i += 2
    return out


def seed(root: Path) -> list[api.RunOutcome]:
    opts = m.RunOptions(out=root, operator=OPERATOR, dut=DUT, keep_inputs=True)
    outs = []
    for args in example_runs():
        if args[0] == "analyze":
            inp = m.AnalyzeInput(trace=REPO / args[1], **_values(m.AnalyzeInput, args[2:]))
            out = api.analyze(inp, opts)
        else:
            model = m.COLOC_INPUTS[args[1]]
            inp = model(radios_file=REPO / args[2], **_values(model, args[3:]))
            out = getattr(api, f"coloc_{args[1]}")(inp, opts)
        print(f"{out.result.verdict:4}  {out.run_dir.name}")
        outs.append(out)
    rep = api.build_report(m.ReportInput(dut=DUT, out=root, prepared_by=OPERATOR))
    print(f"Report {rep.name}: {rep.report.verdict}")
    return outs


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--out", type=Path, help="results root to fill (default: a new temp folder)")
    p.add_argument("--serve", action="store_true", help="start the dashboard on it afterwards")
    p.add_argument("--port", type=int, default=8000)
    a = p.parse_args(argv)
    root = a.out or Path(tempfile.mkdtemp(prefix="rfcomp-dashboard-demo-"))
    root.mkdir(parents=True, exist_ok=True)
    if any(x for x in root.iterdir() if not x.name.startswith(".")):
        print(f"{root} is not empty; pass an empty or new folder.", file=sys.stderr)
        return 2
    os.environ.setdefault("RFCOMP_OPERATOR", OPERATOR)
    seed(root)
    print(f"Results root: {root}")
    if a.serve:
        import uvicorn

        from rfcomp.web import create_app
        from rfcomp.web.settings import WebSettings

        print(f"Dashboard: http://127.0.0.1:{a.port}/")
        uvicorn.run(create_app(WebSettings.from_env(out=root)), host="127.0.0.1", port=a.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
