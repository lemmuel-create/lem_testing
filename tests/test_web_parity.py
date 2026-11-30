"""Parity: every example run gives the same results through the dashboard as through the CLI.

Each of the 13 example runs (examples/report/build_example_report.py) goes through the CLI into one
results root and through the web forms (upload + options) into another. The run.json documents
must be identical apart from the timestamp, run id, operator and file paths, and every CSV
(checks, trace used, co-location tables) identical apart from the run_id column.
"""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner
from web_helpers import DUT, REPO, client, example_runs, post_run, run_name_from

from rfcomp.cli import app

RUNS = example_runs()
#: run fields that legitimately differ between the two roots
RUN_VOLATILE = {
    "run_name",
    "run_id",
    "timestamp_local",
    "timestamp_utc",
    "operator",
    "input_file",
    "offset_file",
    "second_trace_file",
    "gnss_trace_file",
    "results_folder",
}
SETTINGS_PATHS = {"trace", "offsetFile", "secondTrace", "gnssTrace", "radioList"}
NAME_RE = re.compile(r"^\d{8}-\d{6}_(?P<middle>.+)_[0-9a-f]{6}$")


def _strip(doc: dict[str, Any]) -> dict[str, Any]:
    doc = json.loads(json.dumps(doc))
    for k in RUN_VOLATILE:
        doc["run"].pop(k, None)
    for k in SETTINGS_PATHS:
        doc["settings"].pop(k, None)
    return doc


def _csv(path: Path) -> list[list[str]]:
    with open(path, newline="", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    if rows and rows[0] and rows[0][0] == "run_id":
        rows = [r[1:] for r in rows]
    return rows


def test_example_runs_are_the_13_documented() -> None:
    assert len(RUNS) == 13
    assert sum(1 for r in RUNS if r[0] == "coloc") == 3


@pytest.mark.parametrize("args", RUNS, ids=[" ".join(r[:3]).replace("/", "_") for r in RUNS])
def test_web_matches_cli(args: list[str], tmp_path: Path) -> None:
    cli_root, web_root = tmp_path / "cli", tmp_path / "web"
    cli_root.mkdir()
    web_root.mkdir()
    cli_args = [
        args[0],
        *([args[1], str(REPO / args[2])] if args[0] == "coloc" else [str(REPO / args[1])]),
        *(args[3:] if args[0] == "coloc" else args[2:]),
    ]
    r = CliRunner().invoke(
        app, [*cli_args, "--dut", DUT, "--operator", "cli", "--out", str(cli_root)]
    )
    assert r.exit_code in (0, 1), r.output
    (cli_dir,) = [p for p in cli_root.iterdir() if p.is_dir()]

    name = run_name_from(post_run(client(web_root), args, operator="web"))
    web_dir = web_root / name

    cm, wm = NAME_RE.match(cli_dir.name), NAME_RE.match(name)
    assert cm and wm and cm["middle"] == wm["middle"]  # same tech and file stem

    def doc(d: Path) -> dict[str, Any]:
        return json.loads((d / f"{d.name}_run.json").read_text(encoding="utf-8"))

    cli_doc, web_doc = doc(cli_dir), doc(web_dir)
    assert web_doc["run"]["operator"] == "web" and cli_doc["run"]["operator"] == "cli"
    assert _strip(web_doc) == _strip(cli_doc)
    # the dashboard records its copies of the inputs, with the same hashes
    assert web_doc["run"]["input_file"].startswith("inputs/")
    assert (web_dir / web_doc["run"]["input_file"]).is_file()

    def csvs(d: Path) -> dict[str, list[list[str]]]:
        return {p.name[len(d.name) :]: _csv(p) for p in d.glob("*.csv")}

    cli_csv, web_csv = csvs(cli_dir), csvs(web_dir)
    assert set(cli_csv) == set(web_csv)
    assert "_checks.csv" in cli_csv
    for suffix in cli_csv:
        assert web_csv[suffix] == cli_csv[suffix], suffix
    assert (web_dir / f"{name}_plot.png").is_file()
    assert {p.name[len(cli_dir.name) :] for p in cli_dir.iterdir()} == {
        p.name[len(name) :] for p in web_dir.iterdir() if p.name != "inputs"
    }
