"""`rfcomp report`: device reports from runs in a results root (tmp dirs only, see conftest.py)."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from rfcomp.cli import app
from rfcomp.reports import device_report as dr
from rfcomp.reports import run_outputs as ro

EX = Path(__file__).parents[1] / "examples"
HALOW_PASS = EX / "halow" / "halow_sim_1mhz_915_24dbm_pass.csv"  # PASS, band edge N/A
HALOW_FAIL = EX / "halow" / "halow_sim_1mhz_902p5_24dbm_fail.csv"
CBRS_PASS = EX / "cbrs" / "cbrs_eud_sensor_pass.csv"
COLOC = EX / "coloc" / "specter_sensor.yaml"
DUT = "Sensor A"
runner = CliRunner()


def cli(*args: str | Path):  # type: ignore[no-untyped-def]
    return runner.invoke(app, list(map(str, args)))


def analyze_halow(root: Path, trace: Path, center: float, dut: str = DUT) -> str:
    r = cli(
        "analyze", trace, "--tech", "halow", "--antenna-gain", "6", "--center", center,
        "--dut", dut, "--out", root, "--operator", "tester",
    )  # fmt: skip
    assert r.exit_code in (0, 1), r.output
    return Path(r.output.rsplit("Results: ", 1)[1].strip()).name


def analyze_cbrs(root: Path, dut: str = DUT) -> str:
    r = cli(
        "analyze", CBRS_PASS, "--tech", "cbrs", "--class", "eud", "--bw", "10",
        "--channel-low", "3620", "--antenna-gain", "2", "--dut", dut, "--out", root,
        "--operator", "tester", "--no-plot",
    )  # fmt: skip
    assert r.exit_code == 0, r.output
    return Path(r.output.rsplit("Results: ", 1)[1].strip()).name


def set_date(root: Path, name: str, when: str) -> None:
    """Move a run to another day (timestamp fields only) and rebuild the log."""
    rj = root / name / f"{name}_run.json"
    doc = json.loads(rj.read_text(encoding="utf-8"))
    doc["run"]["timestamp_local"] = f"{when}T10:00:00-08:00"
    doc["run"]["timestamp_utc"] = f"{when}T18:00:00+00:00"
    rj.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    ro.rebuild_log(root)


def set_status(root: Path, name: str, label_prefix: str, status: str, note: str = "") -> None:
    """Give a check another stored result type (e.g. MEASURE before v0.6.1, or an unknown one)."""
    rj = root / name / f"{name}_run.json"
    doc = json.loads(rj.read_text(encoding="utf-8"))
    c = next(c for c in doc["checks"] if c["label"].startswith(label_prefix))
    c.update(status=status, passed=None, limit=None, margin=None, note=note or c["note"])
    rj.write_text(json.dumps(doc, indent=2), encoding="utf-8")


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory) -> dict[str, object]:
    """One shared set of runs; each test copies it (analysing is the slow part)."""
    root = tmp_path_factory.mktemp("runs")
    names = {
        "pass": analyze_halow(root, HALOW_PASS, 915),
        "fail": analyze_halow(root, HALOW_FAIL, 902.5),
        "cbrs": analyze_cbrs(root),
        "other": analyze_halow(root, HALOW_PASS, 915, dut="Other device"),
    }
    r = cli("coloc", "mpe", COLOC, "--dut", DUT, "--out", root, "--operator", "tester")
    assert r.exit_code == 0, r.output
    names["mpe"] = Path(r.output.rsplit("Results: ", 1)[1].strip()).name
    r = cli("coloc", "plan", COLOC, "--dut", DUT, "--out", root, "--operator", "tester")
    assert r.exit_code == 0, r.output
    names["plan"] = Path(r.output.rsplit("Results: ", 1)[1].strip()).name
    set_date(root, names["pass"], "2026-10-01")
    set_date(root, names["fail"], "2026-10-15")
    set_date(root, names["cbrs"], "2026-11-01")
    return {"root": root, **names}


@pytest.fixture
def runs(base: dict[str, object], tmp_path: Path) -> dict[str, object]:
    root = tmp_path / "results"
    shutil.copytree(base["root"], root)  # type: ignore[arg-type]
    return {**base, "root": root}


def report(root: Path, *args: str | Path):  # type: ignore[no-untyped-def]
    return cli("report", "--out", root, "--prepared-by", "Lab", *args)


def output(r) -> tuple[Path, str, dict[str, object]]:  # type: ignore[no-untyped-def]
    """The report folder a `report()` call printed, its HTML and its manifest."""
    d = Path(r.output.rsplit("Report: ", 1)[1].strip())
    html = (d / f"{d.name}.html").read_text(encoding="utf-8")
    manifest = json.loads((d / f"{d.name}_manifest.json").read_text(encoding="utf-8"))
    return d, html, manifest


def included(manifest: dict[str, object]) -> list[str]:
    return [r["run_name"] for r in manifest["runs"]]  # type: ignore[index, union-attr]


# --------------------------------------------------------------------------------- selection
def test_selects_by_dut(runs: dict[str, object]) -> None:
    root = runs["root"]
    r = report(root, "--dut", DUT)  # type: ignore[arg-type]
    assert r.exit_code == 1, r.output  # the 902.5 MHz HaLow run fails
    d, html, m = output(r)
    assert sorted(included(m)) == sorted(
        str(runs[k]) for k in ("pass", "fail", "cbrs", "mpe", "plan")
    )
    assert str(runs["other"]) not in html
    assert re.fullmatch(r"\d{8}-\d{6}_sensor-a_[0-9a-f]{6}", d.name)
    assert sorted(p.name for p in d.iterdir()) == [
        f"{d.name}.html",
        f"{d.name}_manifest.json",
    ]


def test_selects_by_date(runs: dict[str, object]) -> None:
    root = runs["root"]
    r = report(root, "--dut", DUT, "--since", "2026-10-10", "--until", "2026-11-01")  # type: ignore[arg-type]
    assert r.exit_code == 1, r.output
    _, html, m = output(r)
    assert included(m) == [runs["fail"], runs["cbrs"]]  # report order: halow, then cbrs
    assert "2026-10-10 to 2026-11-01" in html
    r = report(root, "--dut", DUT, "--until", "2026-10-01")  # type: ignore[arg-type]
    assert r.exit_code == 0, r.output
    assert included(output(r)[2]) == [runs["pass"]]  # type: ignore[arg-type]


def test_selects_by_run_name(runs: dict[str, object]) -> None:
    root = runs["root"]
    r = report(root, "--dut", DUT, "--run", runs["cbrs"], "--run", runs["pass"])  # type: ignore[arg-type]
    assert r.exit_code == 0, r.output
    assert included(output(r)[2]) == [runs["pass"], runs["cbrs"]]  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "args, msg",
    [
        (["--dut", "Nobody"], "no runs for DUT 'Nobody'"),
        (["--dut", "sensor a"], "Did you mean 'Sensor A'"),
        (["--dut", DUT, "--run", "nope"], "run nope not found"),
        (["--dut", "Other device", "--run", "PASS_RUN"], "is for DUT 'Sensor A'"),
        (["--dut", DUT, "--run", "PASS_RUN", "--since", "2026-11-01"], "outside --since"),
        (["--dut", DUT, "--since", "2026-11-02", "--until", "2026-11-01"], "is after --until"),
        (["--dut", DUT, "--since", "11/02/2026"], "must be YYYY-MM-DD"),
        (["--dut", DUT, "--since", "2027-01-01"], "in that date range"),
    ],
)
def test_bad_input_exits_2(runs: dict[str, object], args: list[str], msg: str) -> None:
    root = runs["root"]
    args = [str(runs["pass"]) if a == "PASS_RUN" else a for a in args]
    r = report(root, *args)  # type: ignore[arg-type]
    assert r.exit_code == 2, r.output
    assert msg in r.output
    assert not (root / ro.REPORTS_DIR).exists()  # type: ignore[operator]


def test_missing_root_exits_2(tmp_path: Path) -> None:
    r = report(tmp_path / "nowhere", "--dut", DUT)
    assert r.exit_code == 2 and "does not exist" in r.output


def test_latest_only(runs: dict[str, object]) -> None:
    root = runs["root"]
    newer = analyze_halow(root, HALOW_PASS, 915)  # type: ignore[arg-type]  # same tech/channel
    r = report(root, "--dut", DUT, "--latest-only")  # type: ignore[arg-type]
    names = included(output(r)[2])  # type: ignore[arg-type]
    assert newer in names and runs["pass"] not in names
    assert runs["fail"] in names  # 902.5 MHz is another channel
    assert r.exit_code == 1
    r = report(root, "--dut", DUT)  # type: ignore[arg-type]
    names = included(output(r)[2])  # type: ignore[arg-type]
    assert newer in names and runs["pass"] in names


def test_rebuilds_missing_log(runs: dict[str, object]) -> None:
    root: Path = runs["root"]  # type: ignore[assignment]
    (root / ro.LOG_NAME).unlink()
    r = report(root, "--dut", DUT, "--run", runs["cbrs"])
    assert r.exit_code == 0, r.output
    assert (root / ro.LOG_NAME).is_file()


def test_log_rebuild_ignores_reports(runs: dict[str, object]) -> None:
    root: Path = runs["root"]  # type: ignore[assignment]
    assert report(root, "--dut", DUT).exit_code == 1
    _, n, skipped = ro.rebuild_log(root)
    assert n == 6 and skipped == []


# ----------------------------------------------------------------------------------- content
def test_exit_0_when_nothing_fails(runs: dict[str, object]) -> None:
    root = runs["root"]
    r = report(root, "--dut", DUT, "--run", runs["pass"])  # type: ignore[arg-type]
    assert r.exit_code == 0, r.output
    _, html, _ = output(r)
    # the band-edge check is N/A: never a plain PASS
    assert f"Overall: {dr.VERDICT_OPEN}" in html


def test_action_list_and_result_types(runs: dict[str, object]) -> None:
    root: Path = runs["root"]  # type: ignore[assignment]
    set_status(root, str(runs["mpe"]), "Exposure ratio: CBRS", "MEASURE", "Verify by measurement.")
    set_status(root, str(runs["plan"]), "Sum of exposure", "REVISIT", "A future result type.")
    r = report(root, "--dut", DUT)
    assert r.exit_code == 1
    assert "1 MEASURE" in r.output
    _, html, _ = output(r)
    actions = html.split('<section id="actions">')[1].split("</section>")[0]
    fails = actions.split('id="actions-fail"')[1].split('id="actions-na"')[0]
    assert "Band edge (peak)" in fails and "-7.89 dB" in fails  # FAIL with its margin
    na = actions.split('id="actions-na"')[1].split('id="actions-measure"')[0]
    assert "Band edge (peak)" in na and "Not evaluated: trace does not cross 902 or 928" in na
    measure = actions.split('id="actions-measure"')[1].split('id="actions-review"')[0]
    assert "Exposure ratio: CBRS" in measure and "Verify by measurement." in measure
    review = actions.split('id="actions-review"')[1].split('id="actions-other"')[0]
    assert "20 dB BW in band [RF review]" in review
    other = actions.split('id="actions-other"')[1]
    assert "REVISIT" in other and 'class="st st-other">REVISIT' in other
    for s in ("PASS", "FAIL", "INFO", "N/A", "MEASURE", "REVISIT"):
        assert f">{s}</td>" in html


def test_measure_from_coloc_im(tmp_path: Path) -> None:
    """coloc im (v0.6.1): Part 15 products in restricted bands are MEASURE, not FAIL."""
    root = tmp_path / "results"
    r = cli("coloc", "im", COLOC, "--dut", DUT, "--out", root)
    assert r.exit_code == 0, r.output
    r = report(root, "--dut", DUT)
    assert r.exit_code == 0, r.output
    _, html, _ = output(r)
    assert f"Overall: {dr.VERDICT_OPEN}" in html
    measure = html.split('id="actions-measure"')[1].split('id="actions-review"')[0]
    assert measure.count('class="st st-measure">MEASURE') >= 1
    assert "Verify ≤ §15.209 level" in measure


def test_sections_and_settings(runs: dict[str, object]) -> None:
    root = runs["root"]
    r = report(root, "--dut", DUT, "--title", "Lab file 42")  # type: ignore[arg-type]
    _, html, _ = output(r)
    order = [
        'id="cover"', 'id="summary"', 'id="actions"', 'id="runs"', 'id="coloc"',
        'id="traceability"', 'id="signoff"',
    ]  # fmt: skip
    pos = [html.index(s) for s in order]
    assert pos == sorted(pos)
    assert "<title>Lab file 42</title>" in html and "Prepared by</th><td>Lab" in html
    assert "Pre-compliance reference, not legal advice" in html
    assert "100 kHz (source: file)" in html  # RBW and its source
    assert "0.00 dB (source: none)" in html  # offset and its source
    assert "6 dBi" in html and "peak method" in html
    assert html.count("data:image/png;base64,") == 4  # cbrs ran with --no-plot
    assert "run made with --no-plot" in html
    assert "Test matrix" in html and "Unintentional radiated emissions" in html
    assert "In RF review" in html
    # traceability: input file and its hash, run.json hash
    rj = Path(root) / str(runs["fail"]) / f"{runs['fail']}_run.json"  # type: ignore[arg-type]
    run = json.loads(rj.read_text(encoding="utf-8"))["run"]
    assert run["input_sha256"] in html and run["results_folder"] in html
    assert hashlib.sha256(rj.read_bytes()).hexdigest() in html
    # no network or external assets
    assert not re.search(r"""(src|href)=["'](https?:)?//""", html)
    assert "@import" not in html and "<script" not in html


def test_manifest_hashes(runs: dict[str, object]) -> None:
    root: Path = runs["root"]  # type: ignore[assignment]
    r = report(root, "--dut", DUT)
    d, _, m = output(r)
    assert m["dut"] == DUT and m["format"] == "html"
    for r in m["runs"]:  # type: ignore[union-attr]
        rj = root / r["run_name"] / r["run_json"]
        assert r["sha256"] == hashlib.sha256(rj.read_bytes()).hexdigest()
    html = d / f"{d.name}.html"
    assert m["files"] == {html.name: hashlib.sha256(html.read_bytes()).hexdigest()}


def test_html_is_deterministic(runs: dict[str, object]) -> None:
    root: Path = runs["root"]  # type: ignore[assignment]
    assert report(root, "--dut", DUT).exit_code == 1
    assert report(root, "--dut", DUT).exit_code == 1
    a, b = sorted((root / ro.REPORTS_DIR).iterdir())
    assert a != b  # never overwritten
    ha = (a / f"{a.name}.html").read_bytes().decode("utf-8")
    hb = (b / f"{b.name}.html").read_bytes().decode("utf-8")
    assert len(dr.GENERATED_RE.findall(ha)) == 1
    assert dr.GENERATED_RE.sub("", ha) == dr.GENERATED_RE.sub("", hb)
    # and in-process, with different generation times
    sel = dr.Selection(dut=DUT)
    t0 = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)
    x = dr.build(dr.select_runs(root, sel), sel, title="T", prepared_by="P", generated=t0)
    y = dr.build(
        dr.select_runs(root, sel), sel, title="T", prepared_by="P",
        generated=t0 + dt.timedelta(hours=5),
    )  # fmt: skip
    assert x.html != y.html
    assert dr.GENERATED_RE.sub("", x.html) == dr.GENERATED_RE.sub("", y.html)


def test_pdf_missing_extra_exits_2(
    runs: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(dr, "pdf_available", lambda: False)
    root = runs["root"]
    r = report(root, "--dut", DUT, "--format", "both")  # type: ignore[arg-type]
    assert r.exit_code == 2 and "'pdf' extra" in r.output
    assert not (Path(root) / ro.REPORTS_DIR).exists()  # type: ignore[arg-type]


@pytest.mark.skipif(not dr.pdf_available(), reason="pdf extra (WeasyPrint) not installed")
def test_pdf(runs: dict[str, object]) -> None:
    root: Path = runs["root"]  # type: ignore[assignment]
    r = report(root, "--dut", DUT, "--run", runs["pass"], "--format", "both")
    assert r.exit_code == 0, r.output
    d, html, m = output(r)
    pdf = d / f"{d.name}.pdf"
    assert pdf.read_bytes()[:5] == b"%PDF-"
    assert set(m["files"]) == {f"{d.name}.html", pdf.name}  # type: ignore[arg-type]
    # --format pdf still keeps the HTML the PDF was rendered from
    r = report(root, "--dut", DUT, "--run", runs["pass"], "--format", "pdf")
    d2, html2, _ = output(r)
    assert (d2 / f"{d2.name}.pdf").is_file()
    assert dr.GENERATED_RE.sub("", html) == dr.GENERATED_RE.sub("", html2)
