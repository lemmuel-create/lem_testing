"""`rfcomp coloc im | mpe | plan` (examples/coloc radio lists; tmp dirs only, see conftest.py)."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from rfcomp.cli import app
from rfcomp.coloc import radiolist
from rfcomp.reports.run_outputs import LOG_COLUMNS

EX = Path(__file__).parents[1] / "examples" / "coloc"
YAML = EX / "specter_sensor.yaml"
CSV = EX / "specter_sensor_portable.csv"
runner = CliRunner()
ANSI = re.compile(r"\x1b\[[0-9;]*m")
BOX = re.compile(r"[\s│╭╮╰╯─]+")


def plain(text: str) -> str:
    """Output without colour, Rich box borders or line wrapping (the width differs on CI)."""
    return BOX.sub(" ", ANSI.sub("", text))


def run(*args: str | Path):  # type: ignore[no-untyped-def]
    return runner.invoke(app, ["coloc", *map(str, args)])


def folder(out: Path) -> Path:
    (d,) = [p for p in out.iterdir() if p.is_dir()]
    return d


def rows(path: Path) -> list[dict[str, str]]:
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


@pytest.mark.parametrize(
    "cmd, code, tables",
    [
        ("im", 0, ["products"]),
        ("mpe", 0, ["exposure"]),
        ("plan", 0, ["paths", "plan"]),
    ],
)
def test_specter_yaml(tmp_path: Path, cmd: str, code: int, tables: list[str]) -> None:
    r = run(cmd, YAML, "--out", tmp_path, "--dut", "Specter sensor")
    assert r.exit_code == code, r.output
    assert "In RF review" in r.output and "Pre-compliance reference" in r.output
    d = folder(tmp_path)
    assert d.name.endswith(d.name.split("_")[-1]) and f"_coloc-{cmd}_specter_sensor_" in d.name
    n = d.name
    for suffix in (
        "checks.csv",
        "run.json",
        "radios_used.csv",
        "plot.png",
        *(f"{t}.csv" for t in tables),
    ):
        assert (d / f"{n}_{suffix}").is_file(), suffix
    assert not (d / f"{n}_trace_used.csv").exists()
    (log,) = rows(tmp_path / "runs_log.csv")
    assert list(log) == LOG_COLUMNS
    assert log["tech"] == f"coloc-{cmd}" and log["radios"] == "4" and log["points"] == ""
    assert log["verdict"] == ("FAIL" if code else "PASS")
    if cmd != "im":
        assert log["use_condition"] == "mobile" and log["separation_cm"] == "20.0"


def test_radios_used_round_trips(tmp_path: Path) -> None:
    run("mpe", YAML, "--out", tmp_path)
    d = folder(tmp_path)
    used = radiolist.load_file(d / f"{d.name}_radios_used.csv")
    orig = radiolist.load_file(YAML)
    assert [r.model_dump(exclude={"line"}) for r in used.rows] == [
        r.model_dump(exclude={"line"}) for r in orig.rows
    ]
    assert used.separation_cm == orig.separation_cm


def test_im_products_csv_and_json(tmp_path: Path) -> None:
    r = run("im", YAML, "--out", tmp_path, "--json")
    assert r.exit_code == 0
    doc = json.loads(r.output)
    assert doc["verdict"] == "PASS" and doc["settings"]["toMeasure"] == 14
    assert doc["settings"]["gnssL1Hits"] == ["2·f(LTE B13 (Upper 700 C))"]
    assert sum(c["status"] == "MEASURE" for c in doc["checks"]) == 14
    assert doc["tech"] == "coloc-im" and doc["settings"]["products"] == 45
    d = folder(tmp_path)
    prods = rows(d / f"{d.name}_products.csv")
    assert len(prods) == 45
    b13 = next(p for p in prods if p["product"] == "2·f(LTE B13 (Upper 700 C))")
    assert b13["severity"] == "FCC restricted" and b13["to_measure"] == "false"
    hb = next(p for p in prods if p["product"] == "f(Wi-Fi HaLow) − f(LTE B13 (Upper 700 C))")
    assert hb["to_measure"] == "true" and hb["level_15209"] == "43.5 dBµV/m quasi-peak (150 µV/m)"
    assert b13["lands_in"] == "Restricted 1435–1626.5; GNSS L1 receiver"


def test_csv_portable_fails(tmp_path: Path) -> None:
    r = run("mpe", CSV, "--use", "portable", "--out", tmp_path)
    assert r.exit_code == 1, r.output
    assert "SAR evaluation needed" in r.output
    r = run("plan", CSV, "--use", "portable", "--no-mains", "--out", tmp_path / "p")
    assert r.exit_code == 1, r.output
    assert "Certification work: 3 of 3" in r.output


@pytest.mark.parametrize(
    "args, msg",
    [
        (["mpe", CSV], "needs --use and --separation-cm"),
        (["mpe", YAML, "--use", "portable"], "use is mobile in the radio list but portable"),
        (["mpe", YAML, "--separation-cm", "5"], "separation_cm is 20.0 in the radio list"),
        (["mpe", CSV, "--use", "portable", "--separation-cm", "5"], None),
        (["plan", CSV, "--use", "portable"], "needs --mains/--no-mains"),
        (["im", YAML, "--harmonics", "11"], "less than or equal to 10"),
    ],
)
def test_bad_input_exit_2(tmp_path: Path, args: list, msg: str | None) -> None:
    r = run(*args, "--out", tmp_path)
    if msg is None:  # agreeing values are fine
        assert r.exit_code == 1, r.output
        return
    assert r.exit_code == 2, r.output
    assert msg in plain(r.output)


def test_separation_below_half_cm_rejected(tmp_path: Path) -> None:
    f = tmp_path / "r.csv"
    f.write_text("tech,freq_mhz,bw_mhz,pwr_dbm,gain_dbi,duty_pct\nhalow,915,1,24,2,100\n")
    r = run("mpe", f, "--use", "portable", "--separation-cm", "0.4", "--out", tmp_path / "o")
    assert r.exit_code == 2 and "at least 0.5 cm" in r.output


def test_radio_list_error_exit_2(tmp_path: Path) -> None:
    f = tmp_path / "r.csv"
    f.write_text("tech,freq_mhz,bw_mhz\nhalow,915,1\n")
    r = run("mpe", f, "--use", "mobile", "--separation-cm", "20", "--out", tmp_path / "o")
    assert r.exit_code == 2 and "pwr_dbm" in r.output and "gain_dbi" in r.output
    assert not (tmp_path / "o").exists() or not any((tmp_path / "o").iterdir())


def test_im_console_measure_and_gnss(tmp_path: Path) -> None:
    r = run("im", YAML, "--out", tmp_path)
    assert r.exit_code == 0, r.output
    assert "Overall: PASS (14 products to measure)" in r.output
    assert "GNSS desense risk: 1 product on GNSS L1 (2·f(LTE B13 (Upper 700 C)))" in r.output
    (log,) = rows(tmp_path / "runs_log.csv")
    assert log["verdict"] == "PASS" and log["n_fail"] == "0" and log["n_measure"] == "14"


def test_im_channel_out_of_band_fails(tmp_path: Path) -> None:
    f = tmp_path / "r.csv"
    f.write_text("tech,freq_mhz,bw_mhz\nhalow,901,1\n")
    r = run("im", f, "--out", tmp_path / "o")
    assert r.exit_code == 1 and "Overall: FAIL" in r.output


def test_plan_csv_has_measure_rows(tmp_path: Path) -> None:
    run("plan", YAML, "--out", tmp_path)
    d = folder(tmp_path)
    matrix = rows(d / f"{d.name}_plan.csv")
    measure = [r for r in matrix if r["freq_MHz"]]
    assert len(measure) == 14
    r = measure[0]
    assert r["test"].startswith("Radiated spurious, restricted band: ")
    assert r["radios_on"] and r["limit"].startswith("≤ ") and r["limit"].endswith(" at 3 m")
