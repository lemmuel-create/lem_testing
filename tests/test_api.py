"""Service layer (rfcomp.api): framework-free, typed inputs, safe shared results root."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from rfcomp import api
from rfcomp.api import models as m
from rfcomp.reports import run_outputs as ro

REPO = Path(__file__).resolve().parents[1]
API_DIR = REPO / "src" / "rfcomp" / "api"
PASS = REPO / "examples" / "halow" / "halow_sim_1mhz_915_24dbm_pass.csv"
VNA = REPO / "examples" / "halow" / "vna_cable_example.csv"
RADIOS = REPO / "examples" / "coloc" / "specter_sensor.yaml"


def test_api_imports_no_cli_or_web_framework() -> None:
    for py in API_DIR.glob("*.py"):
        tree = ast.parse(py.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for n in names:
                top = n.split(".")[0]
                assert top not in ("typer", "fastapi", "starlette", "click"), f"{py.name}: {n}"
    code = (
        "import sys, rfcomp.api; print(sorted(k for k in ('typer','fastapi') if k in sys.modules))"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert r.stdout.strip() == "[]"


def test_tech_options_cover_every_tech() -> None:
    assert set(m.TECH_OPTIONS) == set(m.Tech)
    assert m.TECH_OPTIONS[m.Tech.unii][0] == "--class"
    for spec in m.TECH_SPEC.values():
        for name in (*spec["options"], *spec["generic"], *spec["required"]):
            assert name in m.AnalyzeInput.model_fields


def test_analyze_returns_result_and_folder(tmp_path: Path) -> None:
    out = api.analyze(
        m.AnalyzeInput(trace=PASS, tech=m.Tech.halow, antenna_gain=6, center=915),
        m.RunOptions(out=tmp_path, operator="t", dut="D", plot=False),
    )
    assert out.result.verdict == "PASS"
    assert out.run_dir.parent == tmp_path
    doc = json.loads((out.run_dir / f"{out.run_dir.name}_run.json").read_text())
    assert doc["run"]["input_file"] == str(PASS)
    assert not (out.run_dir / ro.INPUTS_DIR).exists()
    assert (tmp_path / ro.LOG_NAME).is_file()


def test_bad_input_raises_and_writes_nothing(tmp_path: Path) -> None:
    with pytest.raises(api.InputError, match="--tech unii needs --class, --bw and --channel."):
        api.analyze(
            m.AnalyzeInput(trace=PASS, tech=m.Tech.unii, antenna_gain=1),
            m.RunOptions(out=tmp_path),
        )
    with pytest.raises(api.InputError) as e:
        api.analyze(
            m.AnalyzeInput(trace=PASS, tech=m.Tech.halow, antenna_gain=1, ndb=7),
            m.RunOptions(out=tmp_path),
        )
    assert e.value.param_hint == "--ndb"
    assert list(tmp_path.iterdir()) == []


def test_keep_inputs_copies_files_into_the_run(tmp_path: Path) -> None:
    out = api.analyze(
        m.AnalyzeInput(trace=PASS, tech=m.Tech.halow, antenna_gain=6, offset_from=VNA),
        m.RunOptions(out=tmp_path, plot=False, keep_inputs=True),
    )
    run = json.loads((out.run_dir / f"{out.run_dir.name}_run.json").read_text())
    assert run["run"]["input_file"] == f"inputs/{PASS.name}"
    assert run["run"]["offset_file"] == f"inputs/{VNA.name}"
    assert run["settings"]["trace"] == f"inputs/{PASS.name}"
    assert run["run"]["input_sha256"] == ro.sha256_file(PASS)
    for p in (PASS, VNA):
        assert (out.run_dir / "inputs" / p.name).read_bytes() == p.read_bytes()


def test_coloc_keep_inputs(tmp_path: Path) -> None:
    out = api.coloc_im(
        m.ColocImInput(radios_file=RADIOS), m.RunOptions(out=tmp_path, keep_inputs=True)
    )
    assert (out.run_dir / "inputs" / RADIOS.name).is_file()
    assert out.settings["radioList"] == f"inputs/{RADIOS.name}"
    assert out.meta.input_file == f"inputs/{RADIOS.name}"


def test_concurrent_runs_get_distinct_folders_and_one_full_log(tmp_path: Path) -> None:
    fixed = ro.now_local()
    errors: list[BaseException] = []
    folders: list[Path] = []
    lock = threading.Lock()

    def one() -> None:
        try:
            out = api.analyze(
                m.AnalyzeInput(trace=PASS, tech=m.Tech.halow, antenna_gain=6),
                m.RunOptions(out=tmp_path, plot=False),
            )
            with lock:
                folders.append(out.run_dir)
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    orig = ro.now_local
    ro.now_local = lambda: fixed  # every run in the same second
    try:
        threads = [threading.Thread(target=one) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        ro.now_local = orig
    assert not errors
    assert len(set(folders)) == 8
    path, n, skipped = ro.rebuild_log(tmp_path)
    log_rows = (tmp_path / ro.LOG_NAME).read_text().splitlines()
    assert n == 8 and len(log_rows) == 9 and not skipped
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".")]


def test_log_lock_blocks_another_process(tmp_path: Path) -> None:
    """A CLI process rebuilding the log waits for a lock held here (and vice versa)."""
    pytest.importorskip("fcntl")
    code = (
        "import sys, time; from pathlib import Path; from rfcomp.reports import run_outputs as ro;"
        "t = time.monotonic(); ro.rebuild_log(Path(sys.argv[1])); print(time.monotonic() - t)"
    )
    with ro.log_lock(tmp_path):
        p = subprocess.Popen(
            [sys.executable, "-c", code, str(tmp_path)], stdout=subprocess.PIPE, text=True
        )
        time.sleep(1.0)
        assert p.poll() is None  # still waiting for the lock
    out, _ = p.communicate(timeout=30)
    assert p.returncode == 0
    assert float(out) >= 0.5
    assert (tmp_path / ro.LOG_NAME).is_file()
