"""cbrs.evaluate vs the legacy cbrs-mask page: every case in tests/golden/cbrs/cbrs_mask.json.

Values must match the page within 0.01 dB / 1 kHz. Verdicts must match the page except where rfcomp
deliberately differs (docs/MIGRATION_PLAN.md, "Intentional differences"):
  - SPLIT: the page's EIRP card combines EIRP-per-10-MHz and PSD; rfcomp judges them separately;
  - GUARD: the mask is N/A (never PASS) until the trace covers every mask segment; no golden trace
    spans 3529–3721 MHz, so every page mask PASS becomes N/A here (page FAILs stay FAIL).
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from rfcomp.core.result import Result
from rfcomp.core.trace import Trace
from rfcomp.limits import load
from rfcomp.techs.cbrs import CbrsConfig, evaluate

GOLDEN = Path(__file__).parent / "golden" / "cbrs"
CASES = json.loads((GOLDEN / "cbrs_mask.json").read_text(encoding="utf-8"))["cases"]
TRACES = json.loads((GOLDEN / "traces.json").read_text(encoding="utf-8"))
SEC = load().fcc["cbrs"]
DB, KHZ_HZ, KHZ_MHZ = 0.01, 1e3, 1e-3

# Page EIRP card verdict changed by the split (EIRP part passes, PSD part fails → page card FAIL)
SPLIT_CHANGED = {
    "eirp-catA-5mhz-at-limit",
    "eirp-catA-10mhz-at-limit",
    "eirp-catA-15mhz-at-limit",
    "eirp-catA-20mhz-at-limit",
    "eirp-catB-5mhz-at-limit",
    "eirp-catB-10mhz-at-limit",
    "eirp-catB-15mhz-at-limit",
    "eirp-catB-20mhz-at-limit",
    "psd-catA-20mhz-0p01-over",
    "psd-catB-20mhz-0p01-over",
}


def build_trace(spec: dict) -> Trace:
    if spec["kind"] == "sim":
        return Trace(f=np.array(spec["f"]), a=np.array(spec["a"]), rbw=spec["rbw"])
    ks = np.arange(spec["startK"], spec["stopK"] + 1, spec["stepK"])
    a = np.full(len(ks), float(spec["floor"]))
    for s in spec["segments"]:
        a[(ks >= s["fromK"]) & (ks <= s["toK"])] = s["level"]
    return Trace(f=ks / 1000.0, a=a, rbw=spec["rbw"])


def run(case: dict) -> Result:
    k, g = case["controls"], case["geometry"]
    cfg = CbrsConfig(
        device_class=k["cls"],
        bw_mhz=float(k["bw"]),
        low_mhz=g["lo"],
        antenna_gain_dbi=float(k["gain"]) - float(k["loss"]),  # page path = gain − loss
        papr_db=float(k["papr"]),
    )
    return evaluate(build_trace(TRACES[case["trace"]["sha256"]]), cfg)


def page_ok(card: dict | str) -> bool | None:
    return None if isinstance(card, str) else card["cls"] == "pass"


def checks(r: Result) -> dict:
    return {c.detail["key"]: c for c in r.checks}


def test_case_count() -> None:
    assert len(CASES) == 91


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_values_match_page(case: dict) -> None:
    res, ch = case["res"], checks(run(case))
    assert ch["eirp10"].value == pytest.approx(res["e10"], abs=DB)
    assert ch["psd1"].value == pytest.approx(res["e1"], abs=DB)
    assert ch["aclr"].value == pytest.approx(res["aclr"], abs=DB)
    assert ch["total_eirp"].detail["conductedDbm"] == pytest.approx(res["pow"], abs=DB)
    assert ch["total_eirp"].value == pytest.approx(res["eirpTotal"], abs=DB)
    assert ch["obw"].value == pytest.approx(res["ob"]["bwHz"], abs=KHZ_HZ)
    assert ch["ebw"].value == pytest.approx(res["ebw"]["bwHz"], abs=KHZ_HZ)
    assert ch["mask"].detail["nearWindowHz"] == pytest.approx(res["nearBw"], abs=KHZ_HZ)
    legacy, w = ch["mask"].detail["legacy"], res["worst"]
    assert legacy["margin"] == pytest.approx(w["margin"], abs=DB)
    assert legacy["atMHz"] == pytest.approx(w["at"], abs=KHZ_MHZ)
    assert legacy["levelDbm"] == pytest.approx(w["level"], abs=DB)
    assert legacy["limitDbmPerMHz"] == w["limit"]
    assert legacy["windowHz"] == pytest.approx(w["mbw"], abs=KHZ_HZ)


# Calibrated "at the limit" cases whose judged value rfcomp computes 1 ulp past the limit. The
# window power uses scalar libm (math.pow / math.log10), the same on every CPU; V8's Math.pow
# rounds this case the other way (37.0 vs 37.00000000000001 dBm/MHz, 7e-15 dB).
ULP_DIFFERENCES = {"psd-catB-20mhz-at-limit": "psd1"}


def test_ulp_differences_are_documented() -> None:
    plan = (Path(__file__).parents[1] / "docs" / "MIGRATION_PLAN.md").read_text(encoding="utf-8")
    for case_id in ULP_DIFFERENCES:
        assert case_id in plan


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_verdicts(case: dict) -> None:
    res, disp, k = case["res"], case["display"], case["controls"]
    cls = SEC["classes"][k["cls"]]
    ch = checks(run(case))
    assert ch["channel"].passed is True  # the page only places channels inside the band

    # EIRP per 10 MHz: the page's EIRP part; the card also carries PSD for CBSDs (SPLIT)
    assert ch["eirp10"].passed is (res["e10"] <= cls["eirpDbmPer10MHz"])
    card = page_ok(disp["mEirp"])
    if cls["cbsd"]:
        psd_ok = ch["psd1"].passed
        if case["id"] in ULP_DIFFERENCES:
            # 1 ulp past the limit in rfcomp, exactly on it on the page (see ULP_DIFFERENCES)
            assert psd_ok is False and res["e1"] <= cls["psdDbmPerMHz"]
            assert 0 < ch["psd1"].value - ch["psd1"].limit < 1e-12
            psd_ok = True  # the page's verdict, for the card comparison below
        else:
            assert psd_ok is (res["e1"] <= cls["psdDbmPerMHz"])
        combined = ch["eirp10"].passed and psd_ok
        assert combined is card
        assert (ch["eirp10"].passed is not card) is (case["id"] in SPLIT_CHANGED)
    else:
        assert ch["psd1"].passed is None and ch["eirp10"].passed is card
        assert case["id"] not in SPLIT_CHANGED

    # mask (GUARD): page FAIL stays FAIL; page PASS becomes N/A (trace never covers 3529–3721 MHz)
    mask = ch["mask"]
    assert mask.detail["covered"] is False
    if page_ok(disp["mMask"]):
        assert mask.passed is None and mask.na and "Widen the span to" in mask.note
        assert mask.margin is None or mask.margin >= 0
    else:
        assert mask.passed is False

    # ACLR (EUD) and PAPR (CBSD) share the page's last card
    last = page_ok(disp["mPapr"])
    if cls["cbsd"]:
        assert ch["papr"].passed is last
        assert ch["aclr"].passed is None
    else:
        assert ch["aclr"].passed is last
        assert ch["papr"].passed is None  # reported only (the page always has a PAPR input)


def test_split_and_guard_cases_are_documented() -> None:
    plan = (Path(__file__).parents[1] / "docs" / "MIGRATION_PLAN.md").read_text(encoding="utf-8")
    for case_id in SPLIT_CHANGED:
        assert case_id in plan
    assert "cbrs-guard-na" in plan  # the guard row names the rule that covers every page-PASS case


def test_page_known_answer_case_values() -> None:
    by_id = {c["id"]: c for c in CASES}
    ch = checks(run(by_id["page-test-4"]))  # EUD 20 MHz, 20 dBm: conducted power ≈ 20 dBm
    assert ch["total_eirp"].detail["conductedDbm"] == pytest.approx(20, abs=0.3)
    ch = checks(run(by_id["sim-catA-20mhz-low-30dbm-35dbc"]))  # page test 7 state: mask fails
    assert ch["mask"].passed is False
    assert ch["mask"].detail["segment"] == "-40 dBm/MHz below 3530 MHz"
