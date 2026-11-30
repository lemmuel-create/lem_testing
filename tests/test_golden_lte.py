"""lte.evaluate vs the legacy lte-mask page: every case in tests/golden/lte/lte_mask.json.

The page models one device class (portable limits in Bands 12/13; the other bands do not
distinguish mobile and portable), so every case runs as `portable`.

Values must match the page within 0.01 dB / 1 kHz. Verdicts must match the page except where rfcomp
deliberately differs (docs/MIGRATION_PLAN.md, "Intentional differences"):
  - PS_SPLIT: the page judges Band 13's public-safety ranges and the −13 dBm mask as one card;
    rfcomp judges them separately, so a public-safety failure leaves the −13 dBm mask passing;
  - GUARD: a mask is N/A (never PASS) until the trace covers every segment.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from rfcomp.core.result import Result
from rfcomp.core.trace import Trace
from rfcomp.limits import load
from rfcomp.techs.lte import LteConfig, evaluate

GOLDEN = Path(__file__).parent / "golden" / "lte"
CASES = json.loads((GOLDEN / "lte_mask.json").read_text(encoding="utf-8"))["cases"]
TRACES = json.loads((GOLDEN / "traces.json").read_text(encoding="utf-8"))
SEC = load().fcc["lte"]
DB, KHZ_HZ, KHZ_MHZ = 0.01, 1e3, 1e-3

# page mask card FAIL only through the public-safety limit: −13 dBm mask passes, public safety fails
PS_SPLIT = {
    "page-test-7",
    "mask-B13-ps-low-0p01-over",
    "mask-B13-ps-high-0p01-over",
    "span-B13-ps-full-fails",
}
# page mask PASS, −13 dBm mask N/A: span shorter than one window past the near-edge zone
GUARD_MASK_NA = {"span-B66-short-not-evaluated", "span-B12-short-not-evaluated"}
# public-safety check N/A: span does not reach 763–805 MHz (page card PASS, or FAIL on −13 dBm)
GUARD_PS_NA = {
    "sim-B13-5mhz-mid",
    "mask-B13-far-at-limit",
    "mask-B13-far-0p01-over",
    "mask-B13-near-at-limit",
    "mask-B13-near-0p01-over",
    "span-B13-ps-short-not-evaluated",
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
    cfg = LteConfig(
        band=k["band"],
        bw_mhz=float(k["bw"]),
        device_class="portable",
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
    assert len(CASES) == 127


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_values_match_page(case: dict) -> None:
    res, ch = case["res"], checks(run(case))
    assert ch["power"].value == pytest.approx(res["rad"], abs=DB)
    assert ch["power"].detail["eirpDbm"] == pytest.approx(res["eirp"], abs=DB)
    assert ch["power"].detail["erpDbm"] == pytest.approx(res["erp"], abs=DB)
    assert ch["conducted"].value == pytest.approx(res["pow"], abs=DB)
    assert ch["obw"].value == pytest.approx(res["ob"]["bwHz"], abs=KHZ_HZ)
    assert ch["ebw"].value == pytest.approx(res["ebw"]["bwHz"], abs=KHZ_HZ)
    m = ch["mask"].detail
    assert m["nearWindowHz"] == pytest.approx(res["nearBw"], abs=KHZ_HZ)
    assert m["farWindowHz"] == res["farBw"]
    assert m["nearWidthMHz"] == res["nearW"]
    legacy, w = m["legacy"], res["worst"]
    assert legacy["margin"] == pytest.approx(w["margin"], abs=DB)
    assert legacy["atMHz"] == pytest.approx(w["at"], abs=KHZ_MHZ)
    assert legacy["levelDbm"] == pytest.approx(w["level"], abs=DB)
    assert legacy["limitDbm"] == w["limit"]
    assert legacy["windowHz"] == pytest.approx(w["mbw"], abs=KHZ_HZ)


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_verdicts(case: dict) -> None:
    disp, k, cid = case["display"], case["controls"], case["id"]
    b = SEC["bands"][k["band"]]
    ch = checks(run(case))
    assert ch["channel"].passed is True  # the page only places channels inside the band
    assert ch["power"].label == b["limitType"] == disp["mRadL"].split(" ")[0]
    assert ch["power"].passed is page_ok(disp["mRad"])

    mask, ps = ch["mask"], ch.get("mask_ps")
    assert (ps is not None) is bool(b.get("extraMasks"))
    assert (mask.passed is None) is (cid in GUARD_MASK_NA)
    assert (ps is not None and ps.passed is None) is (cid in GUARD_PS_NA)
    for c in (mask, ps):
        if c is not None and c.passed is None:
            assert c.na and "Widen the span to" in c.note
    if page_ok(disp["mMask"]):
        assert mask.passed is not False and (ps is None or ps.passed is not False)
        assert cid not in PS_SPLIT
    else:
        assert mask.passed is False or (ps is not None and ps.passed is False)
        assert (mask.passed is True) is (cid in PS_SPLIT)
        assert cid not in GUARD_MASK_NA
        if cid in PS_SPLIT:
            assert ps is not None and ps.passed is False

    papr = ch.get("papr")
    if b["paprDb"] is not None:
        assert papr is not None and papr.passed is page_ok(disp["mPapr"])
    else:
        assert page_ok(disp["mPapr"]) is None
        assert papr is not None and papr.passed is None and not papr.na  # reported only


def test_changed_cases_are_documented() -> None:
    plan = (Path(__file__).parents[1] / "docs" / "MIGRATION_PLAN.md").read_text(encoding="utf-8")
    for case_id in PS_SPLIT | GUARD_MASK_NA | GUARD_PS_NA:
        assert case_id in plan


def test_page_known_answer_case_values() -> None:
    by_id = {c["id"]: c for c in CASES}
    ch = checks(run(by_id["page-test-3"]))  # B66 20 MHz mid, 23 dBm: conducted ≈ 23 dBm
    assert ch["conducted"].value == pytest.approx(23, abs=0.3)
    assert 17.5e6 < checks(run(by_id["page-test-4"]))["obw"].value < 18.8e6
    assert checks(run(by_id["page-test-6"]))["power"].label == "ERP"  # B5 uses ERP
    ch = checks(run(by_id["page-test-8"]))  # below 1 GHz: 100 kHz reference, 30 kHz near edge
    assert ch["mask"].detail["farWindowHz"] == 1e5 and ch["mask"].detail["nearWindowHz"] == 3e4
    a = checks(run(by_id["sim-B66-20mhz-low-20dbc-23dbm"]))["mask"].detail["legacy"]["margin"]
    b = checks(run(by_id["sim-B66-20mhz-low-20dbc-18dbm"]))["mask"].detail["legacy"]["margin"]
    assert b - a == pytest.approx(5, abs=0.3)  # mask margin moves 1 dB per dB of power
