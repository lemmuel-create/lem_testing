"""Dashboard pages, forms and safety (uploads, paths, concurrency, worker threads)."""

from __future__ import annotations

import ast
import asyncio
import csv
import json
import re
import threading
import time
from html import escape, unescape
from pathlib import Path
from urllib.parse import quote

import httpx
import pytest
from typer.testing import CliRunner
from web_helpers import DUT, REPO, client, example_runs, post_run, run_name_from

import rfcomp.api
from rfcomp.api.models import TECH_SPEC, AnalyzeInput, Tech
from rfcomp.cli import app as cli_app
from rfcomp.reports import device_report as dr
from rfcomp.reports import run_outputs as ro
from rfcomp.web import create_app, forms, views
from rfcomp.web.app import BANNER
from rfcomp.web.settings import WebSettings
from rfcomp.web.uploads import sanitise_name

HALOW = REPO / "examples" / "halow" / "halow_sim_1mhz_915_24dbm_pass.csv"
HALOW_NO_RBW = REPO / "examples" / "halow" / "halow_bw6_500p5khz_pass.csv"
VNA = REPO / "examples" / "halow" / "vna_cable_example.csv"
RADIOS = REPO / "examples" / "coloc" / "specter_sensor.yaml"
RADIOS_CSV = REPO / "examples" / "coloc" / "specter_sensor_portable.csv"
PAGES = (
    ["/", "/analyze", "/coloc", "/history", "/reports"]
    + [f"/analyze?tech={t.value}" for t in Tech]
    + [f"/coloc?cmd={c}" for c in ("im", "mpe", "plan")]
)


def errors(html: str) -> list[str]:
    from html import unescape

    return [unescape(x) for x in re.findall(r"<strong>Error:</strong> ([^<]*)", html)]


def halow(c, *, name: str = HALOW.name, body: bytes | None = None, **data: str):  # noqa: ANN001, ANN201
    fields = {"tech": "halow", "antenna_gain": "6", "operator": "op", **data}
    return c.post(
        "/analyze",
        data=fields,
        files={"trace": (name, HALOW.read_bytes() if body is None else body, "text/csv")},
        follow_redirects=False,
    )


@pytest.fixture(scope="module")
def populated(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A results root with the 13 example runs (via the web) and one report."""
    root = tmp_path_factory.mktemp("populated")
    c = client(root)
    for args in example_runs():
        run_name_from(post_run(c, args))
    r = c.post("/reports", data={"dut": DUT, "prepared_by": "t"}, follow_redirects=False)
    assert r.status_code == 303
    return root


# ---------------------------------------------------------------------------------- pages
@pytest.mark.parametrize("url", PAGES)
def test_pages_on_empty_root(url: str, tmp_path: Path) -> None:
    r = client(tmp_path).get(url)
    assert r.status_code == 200
    assert BANNER in r.text
    assert "Pre-compliance reference, not legal advice." in r.text


@pytest.mark.parametrize("url", PAGES)
def test_pages_on_populated_root(url: str, populated: Path) -> None:
    r = client(populated).get(url)
    assert r.status_code == 200
    assert BANNER in r.text


def test_run_and_report_pages_on_populated_root(populated: Path) -> None:
    c = client(populated)
    rows = views.read_log(populated)
    assert len(rows) == 13
    for row in rows:
        r = c.get(f"/runs/{row['run_name']}")
        assert r.status_code == 200, row["run_name"]
        assert BANNER in r.text
        assert "Overall: " in r.text
        for f in views.run_files(populated / row["run_name"]):
            assert f"files/{f}" in r.text
    (rep,) = views.list_reports(populated)
    r = c.get(f"/reports/{rep['name']}")
    assert r.status_code == 200 and BANNER in r.text
    assert "<iframe" in r.text


def test_home_counts_and_latest(populated: Path) -> None:
    html = client(populated).get("/").text
    counts = views.verdict_counts(views.read_log(populated))
    assert set(counts) <= {"PASS", "FAIL"}
    for v, n in counts.items():
        assert re.search(rf">{v}</span> {n}</a>", html)
    for href in ("/analyze", "/coloc", "/history", "/reports"):
        assert f'href="{href}"' in html


def test_run_page_shows_console_rounding_and_files(tmp_path: Path) -> None:
    c = client(tmp_path)
    name = run_name_from(halow(c, center="915", dut="D"))
    html = c.get(f"/runs/{name}").text
    doc = json.loads((tmp_path / name / f"{name}_run.json").read_text())
    from rfcomp.core.result import Check
    from rfcomp.reports.console import cells

    for chk in doc["checks"]:
        value, limit, margin = cells(Check.model_validate(chk))
        label = escape(chk["label"] + (" [RF review]" if chk["review"] else ""))
        row = re.search(r'<tr class="\w+"><td>' + re.escape(label) + r"</td>.*?</tr>", html, re.S)
        assert row, chk["label"]
        tds = re.findall(r"<td[^>]*>(.*?)</td>", row.group(0), re.S)
        assert [unescape(x) for x in tds[1:4]] == [value, limit, margin]
        assert f">{chk['status']}</span>" in tds[4]
        assert unescape(tds[5]) == chk["cite"] and unescape(tds[6]) == (chk["note"] or "")
    assert "Overall: PASS" in html
    for col in ("Value", "Limit", "Margin", "Result", "Cite", "Note"):
        assert f">{col}</th>" in html
    assert f"/runs/{name}/files/{name}_plot.png" in html
    for f in ("_checks.csv", "_run.json", "_trace_used.csv", "_plot.png"):
        assert c.get(f"/runs/{name}/files/{name}{f}").status_code == 200
    r = c.get(f"/runs/{name}/files/inputs/{HALOW.name}")
    assert r.status_code == 200 and r.content == HALOW.read_bytes()


def test_healthz(tmp_path: Path) -> None:
    h = client(tmp_path).get("/healthz").json()
    assert h["version"] == rfcomp.__version__
    assert h["results_root"] == str(tmp_path.resolve())
    assert h["writable"] is True
    assert h["limits_version"] and h["commit"]
    assert not [p for p in tmp_path.iterdir()]  # the write probe leaves nothing


def test_healthz_not_writable(tmp_path: Path) -> None:
    import os

    if os.geteuid() == 0:
        pytest.skip("root can write anywhere")
    tmp_path.chmod(0o555)
    try:
        assert client(tmp_path).get("/healthz").json()["writable"] is False
    finally:
        tmp_path.chmod(0o755)


def test_unknown_run_and_report_are_404(tmp_path: Path) -> None:
    c = client(tmp_path)
    assert c.get("/runs/nope").status_code == 404
    assert c.get("/reports/nope").status_code == 404
    assert c.get("/nowhere").status_code == 404


# ---------------------------------------------------------------------------------- forms
@pytest.mark.parametrize("tech", list(Tech))
def test_analyze_form_is_exactly_the_tech_options(tech: Tech, tmp_path: Path) -> None:
    html = client(tmp_path).get(f"/analyze?tech={tech.value}").text
    names = set(re.findall(r'<(?:input|select|textarea)[^>]*\bname="([^"]+)"', html))
    spec = TECH_SPEC[tech]
    expected = {"trace", "antenna_gain", *spec["generic"], *spec["options"]}
    expected |= {"rbw", "offset", "offset_from", "offset_col", "units"}
    expected |= {"tech", "dut", "operator", "notes"}
    assert names == expected
    other = {n for t in Tech if t != tech for n in TECH_SPEC[t]["options"]} - set(spec["options"])
    assert not other & names
    for n in spec["required"]:
        assert re.search(rf'name="{n}"[^>]*\brequired', html), n
    for ff in forms.analyze_fields(tech):
        assert f">{ff.label}" in html and ff.help.split(".")[0][:40].replace("'", "&#39;") in html


def test_form_fields_come_from_the_model() -> None:
    for tech in Tech:
        for ff in forms.analyze_fields(tech):
            f = AnalyzeInput.model_fields[ff.name]
            assert ff.flag == f.json_schema_extra["flag"]  # type: ignore[index]
            assert ff.help == f.description


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"antenna_gain": ""}, "Missing option '--antenna-gain'."),
        (
            {"antenna_gain": "abc"},
            "Invalid value for '--antenna-gain': 'abc' is not a valid float.",
        ),
        ({"ndb": "7"}, "Invalid value for '--ndb': must be 6, 20 or 26"),
        ({"method": "max"}, "Invalid value for '--method': 'max' is not one of 'peak', 'average'."),
        ({"offset": "3", "offset_col": "S12_dB"}, "--offset-col needs --offset-from."),
        ({"operator": ""}, "Operator is required (who ran the measurement)."),
    ],
)
def test_form_validation_errors(data: dict[str, str], message: str, tmp_path: Path) -> None:
    r = halow(client(tmp_path), **data)
    assert r.status_code == 400
    assert errors(r.text) == [message]
    assert not [p for p in tmp_path.iterdir() if not p.name.startswith(".")]


@pytest.mark.parametrize(
    ("tech", "data", "message"),
    [
        ("unii", {}, "--tech unii needs --class, --bw and --channel."),
        ("cbrs", {"device_class": "eud"}, "--tech cbrs needs --class and --bw."),
        ("cbrs", {"device_class": "eud", "bw": "10"}, "--tech cbrs needs exactly one of "
         "--channel-low or --center."),
        ("lte", {"band": "B13"}, "--tech lte needs --device, --bw."),
    ],
)  # fmt: skip
def test_missing_required_option_gives_cli_message(
    tech: str, data: dict[str, str], message: str, tmp_path: Path
) -> None:
    c = client(tmp_path)
    r = c.post(
        "/analyze",
        data={"tech": tech, "antenna_gain": "2", "operator": "op", **data},
        files={"trace": (HALOW.name, HALOW.read_bytes(), "text/csv")},
    )
    assert r.status_code == 400
    assert errors(r.text) == [message]
    # the CLI says the same
    cli = CliRunner().invoke(
        cli_app,
        ["analyze", str(HALOW), "--tech", tech, "--antenna-gain", "2", "--out", str(tmp_path)]
        + [x for k, v in data.items() for x in (forms_flag(k), v)],
    )
    assert cli.exit_code == 2 and message in cli.output


def forms_flag(name: str) -> str:
    return AnalyzeInput.model_fields[name].json_schema_extra["flag"]  # type: ignore[index]


def test_form_keeps_values_after_an_error(tmp_path: Path) -> None:
    r = halow(client(tmp_path), center="915", antenna_gain="x", notes="keep me")
    assert 'value="915"' in r.text and 'value="keep me"' in r.text


def test_stray_fields_for_other_techs_are_ignored(tmp_path: Path) -> None:
    c = client(tmp_path)
    name = run_name_from(halow(c, bw="10", band="B13"))
    doc = json.loads((tmp_path / name / f"{name}_run.json").read_text())
    assert doc["run"]["bw_mhz"] is None and doc["run"]["band"] == ""


def test_optional_files_offset_from_and_peak_trace(tmp_path: Path) -> None:
    c = client(tmp_path)
    r = c.post(
        "/analyze",
        data={"tech": "halow", "antenna_gain": "6", "operator": "op"},
        files={
            "trace": (HALOW.name, HALOW.read_bytes(), "text/csv"),
            "offset_from": (VNA.name, VNA.read_bytes(), "text/csv"),
        },
        follow_redirects=False,
    )
    name = run_name_from(r)
    run = json.loads((tmp_path / name / f"{name}_run.json").read_text())["run"]
    assert run["offset_source"] == "vna"
    assert run["offset_file"] == f"inputs/{VNA.name}"
    assert run["offset_file_sha256"] == ro.sha256_file(VNA)
    wifi = REPO / "examples" / "wifi24" / "wifi24_ch6_ofdm20_17dbm_pass.csv"
    r = c.post(
        "/analyze",
        data={"tech": "wifi24", "antenna_gain": "2", "channel": "6", "operator": "op"},
        files={
            "trace": (wifi.name, wifi.read_bytes(), "text/csv"),
            "peak_trace": (wifi.name, wifi.read_bytes(), "text/csv"),  # same name: deduplicated
        },
        follow_redirects=False,
    )
    name = run_name_from(r)
    run = json.loads((tmp_path / name / f"{name}_run.json").read_text())["run"]
    assert run["input_file"] == f"inputs/{wifi.name}"
    assert run["second_trace_file"] == f"inputs/{wifi.stem}_2.csv"
    assert run["second_trace_sha256"] == run["input_sha256"]


def test_operator_cookie_remembered(tmp_path: Path) -> None:
    c = client(tmp_path)
    run_name_from(halow(c, operator="Ada Lovelace"))
    assert 'value="Ada Lovelace"' in c.get("/analyze?tech=halow").text
    assert 'value="Ada Lovelace"' in c.get("/coloc?cmd=im").text


def test_dut_autocomplete_from_runs_log(tmp_path: Path) -> None:
    c = client(tmp_path)
    run_name_from(halow(c, dut="Gizmo 3000"))
    html = c.get("/analyze?tech=cbrs").text
    assert '<datalist id="duts"><option value="Gizmo 3000"></datalist>' in html


# ---------------------------------------------------------------------------------- coloc
def test_coloc_saved_radio_list(tmp_path: Path) -> None:
    c = client(tmp_path)
    first = run_name_from(
        c.post(
            "/coloc",
            data={"cmd": "im", "operator": "op", "dut": "S"},
            files={"radios_file": (RADIOS.name, RADIOS.read_bytes())},
            follow_redirects=False,
        )
    )
    # a CLI run in the same root: its radios_used.csv is offered too
    CliRunner().invoke(cli_app, ["coloc", "im", str(RADIOS_CSV), "--out", str(tmp_path)])
    html = c.get("/coloc?cmd=mpe").text
    saved = re.findall(r'<option value="([^"]+/[^"]+)"', html)
    assert f"{first}/inputs/{RADIOS.name}" in saved
    assert any(s.endswith("_radios_used.csv") for s in saved)
    r = c.post(
        "/coloc",
        data={"cmd": "mpe", "operator": "op", "dut": "S", "saved": f"{first}/inputs/{RADIOS.name}"},
        follow_redirects=False,
    )
    name = run_name_from(r)
    run = json.loads((tmp_path / name / f"{name}_run.json").read_text())["run"]
    assert run["input_sha256"] == ro.sha256_file(RADIOS)
    assert run["tech"] == "coloc-mpe"
    page = c.get(f"/runs/{name}").text
    assert "Exposure per radio" in page and f"{name}_plot.png" in page


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"cmd": "mpe"}, "coloc mpe needs --use and --separation-cm"),
        ({"cmd": "im", "harmonics": "11"}, "Invalid value for '--harmonics': 11 is not in the "
         "range 2<=x<=10."),
        ({"cmd": "plan", "use": "portable"}, "coloc plan needs --mains/--no-mains"),
        ({"cmd": "im", "saved": "../x/y"}, "saved radio list '../x/y' not found."),
    ],
)  # fmt: skip
def test_coloc_errors(data: dict[str, str], message: str, tmp_path: Path) -> None:
    c = client(tmp_path)
    files = {} if "saved" in data else {"radios_file": (RADIOS_CSV.name, RADIOS_CSV.read_bytes())}
    r = c.post("/coloc", data={"operator": "op", **data}, files=files)
    assert r.status_code == 400
    assert message in errors(r.text)[0]


def test_coloc_needs_a_radio_list(tmp_path: Path) -> None:
    r = client(tmp_path).post("/coloc", data={"cmd": "im", "operator": "op"})
    assert r.status_code == 400
    assert errors(r.text)[0].startswith("Missing argument 'RADIOS_FILE'")


# -------------------------------------------------------------------------------- history
def test_history_filters_and_paging(populated: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    c = client(populated)
    rows = views.read_log(populated)

    def shown(url: str) -> list[str]:
        r = c.get(url)
        assert r.status_code == 200
        return re.findall(r'<a href="/runs/([^"]+)">', r.text)

    assert shown("/history") == [r["run_name"] for r in rows]  # newest first
    assert all("_lte_" in n for n in shown("/history?tech=lte")) and shown("/history?tech=lte")
    fails = shown("/history?verdict=FAIL")
    assert fails == [r["run_name"] for r in rows if r["verdict"] == "FAIL"]
    assert shown(f"/history?dut={quote(DUT)}") == [r["run_name"] for r in rows]
    assert shown("/history?dut=nobody") == []
    day = rows[0]["timestamp_local"][:10]
    assert len(shown(f"/history?since={day}&until={day}")) == 13
    assert shown("/history?until=2000-01-01") == []
    assert c.get("/history?since=2026-13-01").status_code == 400
    monkeypatch.setattr(views, "PAGE_SIZE", 5)
    p1, p3 = shown("/history?page=1"), shown("/history?page=3")
    assert len(p1) == 5 and len(p3) == 3
    assert p1 + shown("/history?page=2") + p3 == [r["run_name"] for r in rows]
    assert "Page 1 of 3" in c.get("/history").text


def test_rebuild_log_button(tmp_path: Path) -> None:
    c = client(tmp_path)
    name = run_name_from(halow(c))
    (tmp_path / ro.LOG_NAME).unlink()
    assert "No runs yet." in c.get("/history").text
    r = c.post("/history/rebuild", follow_redirects=True)
    assert r.status_code == 200
    assert "Rebuilt runs_log.csv: 1 run" in r.text
    assert name in r.text


# -------------------------------------------------------------------------------- reports
def test_report_build_matches_cli(populated: Path, tmp_path: Path) -> None:
    c = client(populated)
    for sel in ({}, {"latest_only": "on"}, {"since": "2000-01-01", "until": "2100-01-01"}):
        r = c.post("/reports", data={"dut": DUT, "prepared_by": "t", **sel})
        assert r.status_code == 200
        name = str(r.url).rsplit("/", 1)[1]
        web = re.search(r'class="overall">Overall: ([^(]+) \((\d+) FAIL, (\d+) N/A, (\d+) '
                        r"MEASURE, (\d+) RF review\) · (\d+) runs", r.text)  # fmt: skip
        args = ["report", "--dut", DUT, "--out", str(populated), "--prepared-by", "t"]
        if "latest_only" in sel:
            args.append("--latest-only")
        if "since" in sel:
            args += ["--since", sel["since"], "--until", sel["until"]]
        cli = CliRunner().invoke(cli_app, args)
        assert cli.exit_code == 1  # the examples include FAILs
        m = re.search(r": (\d+) runs\nOverall: (.+) \((\d+) FAIL, (\d+) N/A, (\d+) MEASURE, "
                      r"(\d+) RF review\)", cli.output)  # fmt: skip
        assert web and m
        assert web.group(1).strip() == m.group(2)
        assert web.groups()[1:5] == m.groups()[2:6]
        assert web.group(6) == m.group(1)
        cli_dir = Path(cli.output.rsplit("Report: ", 1)[1].strip())
        wm = views.manifest(populated / ro.REPORTS_DIR / name)
        cm = views.manifest(cli_dir)
        assert wm["runs"] == cm["runs"] and wm["verdict"] == cm["verdict"]
        assert wm["selection"] == cm["selection"]
        html = c.get(f"/reports/{name}/files/{name}.html?view")
        assert html.status_code == 200 and "sandbox" in html.headers["content-security-policy"]


def test_report_errors(populated: Path) -> None:
    c = client(populated)
    r = c.post("/reports", data={"dut": "Nobody"})
    assert r.status_code == 400
    assert errors(r.text)[0].startswith("no runs for DUT 'Nobody'")
    r = c.post("/reports", data={"dut": DUT, "since": "2026-02-30"})
    assert r.status_code == 400 and "--since must be YYYY-MM-DD" in errors(r.text)[0]


def test_pdf_option_hidden_without_the_extra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(dr, "pdf_available", lambda: False)
    html = client(tmp_path).get("/reports").text
    assert 'value="pdf"' not in html and 'value="both"' not in html
    monkeypatch.setattr(dr, "pdf_available", lambda: True)
    assert 'value="pdf"' in client(tmp_path).get("/reports").text


# --------------------------------------------------------------------------------- safety
def test_upload_size_limit(tmp_path: Path) -> None:
    c = client(tmp_path, max_upload_bytes=4096)
    r = halow(c)  # the example trace is larger than 4 KB
    assert r.status_code == 413
    assert "larger than" in errors(r.text)[0]
    big = client(tmp_path, max_upload_bytes=1024)
    r = halow(big, body=b"1,2\n" * (2 << 20))  # body over the limit + slack: refused unread
    assert r.status_code == 413 and "Upload too large" in r.text
    assert not [p for p in tmp_path.iterdir()]


def test_upload_size_limit_without_content_length(tmp_path: Path) -> None:
    app = create_app(WebSettings(root=tmp_path, max_upload_bytes=1024))

    async def go() -> httpx.Response:
        async def chunks():  # noqa: ANN202 - streamed multipart body, no Content-Length
            yield (
                b'--zz\r\nContent-Disposition: form-data; name="tech"\r\n\r\nhalow\r\n'
                b'--zz\r\nContent-Disposition: form-data; name="trace"; filename="t.csv"\r\n'
                b"Content-Type: text/csv\r\n\r\n"
            )
            for _ in range(64):
                yield b"1,2\n" * (16 * 1024)
            yield b"\r\n--zz--\r\n"

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://t"
        ) as ac:
            return await ac.post(
                "/analyze",
                content=chunks(),
                headers={"content-type": "multipart/form-data; boundary=zz"},
            )

    r = asyncio.run(go())
    assert r.status_code == 413


def test_default_upload_limit_is_50_mb(tmp_path: Path) -> None:
    assert WebSettings(root=tmp_path).max_upload_bytes == 50 * 1024 * 1024
    assert WebSettings.from_env(out=tmp_path).max_upload_bytes == 50 * 1024 * 1024
    assert WebSettings.from_env(out=tmp_path, max_upload_mb=2).max_upload_bytes == 2 * 1024 * 1024


@pytest.mark.parametrize(
    ("name", "body", "message"),
    [
        ("trace.exe", b"1,2\n", "TRACE: trace.exe is not an accepted file type"),
        ("trace.csv", b"", "TRACE: trace.csv is empty."),
        ("trace.csv", b"\x00\x01\x02binary", "TRACE: trace.csv is not a text file."),
        ("trace.csv", b"freq,amp\nnot,numbers\n", "trace.csv: Need at least 10 data rows with "
         "two numeric columns (frequency, dBm)."),
        ("trace.csv", RADIOS.read_bytes(), "trace.csv: Need at least 10 data rows"),
        ("noext", b"1,2\n", "TRACE: noext is not an accepted file type"),
    ],
)  # fmt: skip
def test_bad_trace_files_give_400_with_cli_message(
    name: str, body: bytes, message: str, tmp_path: Path
) -> None:
    r = halow(client(tmp_path), name=name, body=body)
    assert r.status_code == 400
    (err,) = errors(r.text)
    assert err.startswith(message), err
    assert ".tmp-upload" not in r.text  # staging paths are not shown
    assert [p.name for p in tmp_path.iterdir()] == []  # nothing written, staging removed


def test_missing_rbw_gives_cli_message(tmp_path: Path) -> None:
    r = halow(client(tmp_path), name=HALOW_NO_RBW.name, body=HALOW_NO_RBW.read_bytes())
    assert r.status_code == 400
    assert errors(r.text) == [
        f"{HALOW_NO_RBW.name}: the file does not state an RBW; pass --rbw <kHz>."
    ]


@pytest.mark.parametrize(
    ("name", "body", "message"),
    [
        ("r.yaml", b"radios: [\n", "r.yaml"),
        ("r.yaml", b"- tech: martian\n", "r.yaml"),
        ("r.csv", b"\xff\xfe\x00", "RADIOS_FILE: r.csv is not a text file."),
        ("r.csv", b"\xff\xfeab", "RADIOS_FILE: r.csv is not UTF-8 text."),
        ("r.json", b"{}", "RADIOS_FILE: r.json is not an accepted file type"),
    ],
)
def test_bad_radio_lists_give_400(name: str, body: bytes, message: str, tmp_path: Path) -> None:
    r = client(tmp_path).post(
        "/coloc", data={"cmd": "im", "operator": "op"}, files={"radios_file": (name, body)}
    )
    assert r.status_code == 400
    assert message in errors(r.text)[0]


def test_bad_vna_file_gives_400(tmp_path: Path) -> None:
    c = client(tmp_path)
    r = c.post(
        "/analyze",
        data={"tech": "halow", "antenna_gain": "6", "operator": "op"},
        files={
            "trace": (HALOW.name, HALOW.read_bytes(), "text/csv"),
            "offset_from": ("vna.csv", b"a,b\n1,2\n", "text/csv"),
        },
    )
    assert r.status_code == 400
    assert errors(r.text) == ["vna.csv: column 'freq_MHz' not found (columns: a, b)"]


@pytest.mark.parametrize(
    ("given", "saved"),
    [
        ("../../evil.csv", "evil.csv"),
        ("/etc/passwd.csv", "passwd.csv"),
        ("C:\\Users\\x\\trace 1 (copy).csv", "trace_1_copy.csv"),
        (".hidden.csv", "hidden.csv"),
        ("spëctrum–trace.csv", "spectrum_trace.csv"),
        ("....csv", "upload.csv"),
    ],
)
def test_upload_names_are_sanitised(given: str, saved: str, tmp_path: Path) -> None:
    assert sanitise_name(given) == saved
    c = client(tmp_path)
    name = run_name_from(halow(c, name=given))
    run = json.loads((tmp_path / name / f"{name}_run.json").read_text())["run"]
    assert run["input_file"] == f"inputs/{saved}"
    assert run["input_sha256"] == ro.sha256_file(HALOW)
    assert (tmp_path / name / "inputs" / saved).read_bytes() == HALOW.read_bytes()
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted([name, ro.LOG_NAME])


@pytest.mark.parametrize(
    "url",
    [
        "/runs/..",
        "/runs/%2e%2e",
        "/runs/..%2f..%2fetc",
        "/runs/%2Fetc",
        "/runs/{run}/files/../../../../etc/passwd",
        "/runs/{run}/files/..%2f..%2f..%2fetc%2fpasswd",
        "/runs/{run}/files/%2Fetc%2Fpasswd",
        "/runs/{run}/files//etc/passwd",
        "/runs/{run}/files/inputs/../{run}_run.json",
        "/runs/{run}/files/inputs/..%2f..%2fruns_log.csv",
        "/runs/{run}/files/.",
        "/runs/{run}/files/inputs",
        "/runs/reports",
        "/runs/{run}%2f..%2f..",
        "/reports/..%2f{run}/files/{run}_run.json",
        "/reports/{run}/files/{run}_run.json",
        "/reports/%2Fetc/files/passwd",
    ],
)
def test_no_path_traversal(url: str, tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    (tmp_path / "secret.txt").write_text("TOP-SECRET-42")
    c = client(root)
    run = run_name_from(halow(c))
    status, body = raw_get(c.app, url.replace("{run}", run))
    assert status == 404, url
    assert b"TOP-SECRET-42" not in body and b"root:x:" not in body and b'"checks"' not in body


def raw_get(app, url: str) -> tuple[int, bytes]:  # noqa: ANN001
    """GET exactly this path (no client-side normalisation of '..'), as uvicorn passes it."""
    from urllib.parse import unquote

    out: dict = {"body": b""}

    async def go() -> None:
        async def receive():  # noqa: ANN202
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(msg):  # noqa: ANN001, ANN202
            if msg["type"] == "http.response.start":
                out["status"] = msg["status"]
            elif msg["type"] == "http.response.body":
                out["body"] += msg.get("body", b"")

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": unquote(url),
            "raw_path": url.encode(),
            "query_string": b"",
            "root_path": "",
            "headers": [(b"host", b"t")],
            "client": ("127.0.0.1", 1),
            "server": ("t", 80),
        }
        await app(scope, receive, send)

    asyncio.run(go())
    return out["status"], out["body"]


def test_symlinks_in_run_folder_are_not_served(tmp_path: Path) -> None:
    c = client(tmp_path)
    run = run_name_from(halow(c))
    (tmp_path / "outside.txt").write_text("outside")
    (tmp_path / run / "link.txt").symlink_to(tmp_path / "outside.txt")
    assert c.get(f"/runs/{run}/files/link.txt").status_code == 404


def test_no_shell_or_subprocess_in_web_and_api() -> None:
    for pkg in ("web", "api"):
        for py in (REPO / "src" / "rfcomp" / pkg).glob("*.py"):
            tree = ast.parse(py.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import | ast.ImportFrom):
                    mods = [a.name for a in node.names] + [getattr(node, "module", "") or ""]
                    assert "subprocess" not in mods, py
                if isinstance(node, ast.Attribute):
                    assert node.attr not in ("system", "popen", "Popen"), py
                if isinstance(node, ast.keyword) and node.arg == "shell":
                    raise AssertionError(f"{py}: shell=")


def test_concurrent_submissions_get_distinct_runs_and_a_full_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixed = ro.now_local()
    monkeypatch.setattr(ro, "now_local", lambda: fixed)  # all in the same second
    names: list[str] = []
    errs: list[BaseException] = []
    lock = threading.Lock()

    def one() -> None:
        try:
            n = run_name_from(halow(client(tmp_path)))
            with lock:
                names.append(n)
        except BaseException as e:  # noqa: BLE001
            errs.append(e)

    threads = [threading.Thread(target=one) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errs
    assert len(set(names)) == 6
    with open(tmp_path / ro.LOG_NAME, newline="") as fh:
        logged = {r["run_name"] for r in csv.DictReader(fh)}
    assert logged == set(names)
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".")]


def test_slow_analysis_does_not_block_the_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = rfcomp.api.analyze
    on_main: list[bool] = []

    def slow(*a, **k):  # noqa: ANN002, ANN003, ANN202
        on_main.append(threading.current_thread() is threading.main_thread())
        time.sleep(3.0)
        return real(*a, **k)

    monkeypatch.setattr(rfcomp.api, "analyze", slow)
    app = create_app(WebSettings(root=tmp_path))

    async def go() -> tuple[float, float]:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://t"
        ) as ac:
            assert (await ac.get("/healthz")).status_code == 200  # warm up (imports)
            t0 = time.monotonic()

            async def run() -> float:
                r = await ac.post(
                    "/analyze",
                    data={"tech": "halow", "antenna_gain": "6", "operator": "op"},
                    files={"trace": (HALOW.name, HALOW.read_bytes(), "text/csv")},
                )
                assert r.status_code == 303
                return time.monotonic() - t0

            async def health() -> float:
                await asyncio.sleep(0.3)
                r = await ac.get("/healthz")
                assert r.status_code == 200
                return time.monotonic() - t0

            return tuple(await asyncio.gather(run(), health()))  # type: ignore[return-value]

    t_run, t_health = asyncio.run(go())
    assert on_main == [False]  # analysis ran in a worker thread
    assert t_run >= 3.0
    assert t_health < t_run - 1.5  # answered while the analysis was still running


def test_plot_uses_agg_like_the_cli(tmp_path: Path) -> None:
    c = client(tmp_path)
    name = run_name_from(halow(c))
    import matplotlib

    assert matplotlib.get_backend().lower() == "agg"
    png = (tmp_path / name / f"{name}_plot.png").read_bytes()
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


def test_root_shared_with_cli(tmp_path: Path) -> None:
    """A CLI run appears in the dashboard and a dashboard run in the CLI's log rebuild."""
    c = client(tmp_path)
    web_run = run_name_from(halow(c))
    r = CliRunner().invoke(
        cli_app,
        ["analyze", str(HALOW), "--tech", "halow", "--antenna-gain", "6", "--out", str(tmp_path)],
    )
    assert r.exit_code == 0
    rows = views.read_log(tmp_path)
    assert len(rows) == 2 and web_run in {x["run_name"] for x in rows}
    cli_run = next(x["run_name"] for x in rows if x["run_name"] != web_run)
    assert c.get(f"/runs/{cli_run}").status_code == 200
    r = CliRunner().invoke(cli_app, ["log", "rebuild", "--out", str(tmp_path)])
    assert "2 runs" in r.output and "Skipped" not in r.output


def test_rfcomp_results_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RFCOMP_RESULTS", str(tmp_path / "env-root"))
    assert WebSettings.from_env().root == (tmp_path / "env-root").resolve()
    assert WebSettings.from_env(out=tmp_path / "flag").root == (tmp_path / "flag").resolve()
    monkeypatch.delenv("RFCOMP_RESULTS")
    assert WebSettings.from_env().root == (Path.home() / "rfcomp-results").resolve()


def test_serve_command_help() -> None:
    r = CliRunner().invoke(cli_app, ["serve", "--help"], env={"NO_COLOR": "1", "COLUMNS": "200"})
    assert r.exit_code == 0
    text = re.sub(r"\x1b\[[0-9;]*m", "", r.output)  # CI terminals may force colour
    for opt in ("--host", "--port", "--out", "--max-upload-mb"):
        assert opt in text


def test_seed_example_root(tmp_path: Path) -> None:
    import importlib.util

    path = REPO / "examples" / "dashboard" / "seed_example_root.py"
    spec = importlib.util.spec_from_file_location("seed_example_root", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.main(["--out", str(tmp_path / "demo")]) == 0
    rows = views.read_log(tmp_path / "demo")
    assert len(rows) == 13 and {r["dut"] for r in rows} == {DUT}
    assert sum(r["verdict"] == "FAIL" for r in rows) == 5
    (rep,) = views.list_reports(tmp_path / "demo")
    assert rep["verdict"] == "FAIL" and rep["n_runs"] == 13
    assert mod.main(["--out", str(tmp_path / "demo")]) == 2  # not empty: refused
