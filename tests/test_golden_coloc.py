"""Golden tests: rfcomp.coloc against the legacy co-location pages (tests/golden/coloc/).

Each case is a radio list and page controls captured from tools/coloc-im, coloc-mpe or coloc-plan
by scripts/capture_coloc.js. The port must reproduce the page's products, exposure values, paths
and test matrix (text included), and every page verdict except the listed intentional differences.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest

from rfcomp.coloc import im, mpe, plan
from rfcomp.coloc.radios import Radio, techs
from rfcomp.core.units import js_to_fixed
from rfcomp.reports.console import status

GOLDEN = Path(__file__).parent / "golden" / "coloc"
IM = json.loads((GOLDEN / "coloc_im.json").read_text(encoding="utf-8"))["cases"]
MPE = json.loads((GOLDEN / "coloc_mpe.json").read_text(encoding="utf-8"))["cases"]
PLAN = json.loads((GOLDEN / "coloc_plan.json").read_text(encoding="utf-8"))["cases"]
MHZ_TOL = 1e-9  # products are sums of channel edges: exact up to float rounding (spec: 1 kHz)
REL = 1e-12


def num(v: Any) -> float:
    return math.inf if v == "Infinity" else float(v)


def page_d(dist: str) -> float:
    """The pages' distance: Math.max(0.5, +dist || 20)."""
    x = float(dist) if dist.strip() else 0.0
    return max(0.5, x or 20.0)


def radios_of(case: dict[str, Any], **extra: Any) -> list[Radio]:
    out = []
    for r in case["radios"]:
        r = dict(r)
        if extra and techs()[r["tech"]].licensed:
            r["deviceClass"] = "portable" if techs()[r["tech"]].lteBand else "eud"
        out.append(Radio(**r))
    return out


def text(card: Any) -> str:
    """A card's text (cards with a pass/fail class are stored as {text, cls})."""
    return card["text"] if isinstance(card, dict) else card


def ids(cases: list[dict[str, Any]]) -> list[str]:
    return [c["id"] for c in cases]


# ---------------------------------------------------------------------------------------------- im
@pytest.mark.parametrize("case", IM, ids=ids(IM))
def test_im_products_match_page(case: dict[str, Any]) -> None:
    radios = radios_of(case)
    cfg = im.ImConfig(harmonics=int(case["controls"]["hmax"]), im5=bool(case["controls"]["im5"]))
    got = im.products(radios, hmax=cfg.harmonics, im5=cfg.im5)
    want = case["products"]
    assert [p.label for p in got] == [p["label"] for p in want]
    for p, w in zip(got, want, strict=True):
        assert p.order == w["order"] and p.kind == w["kind"] and list(p.srcs) == w["srcs"]
        assert p.rng[0] == pytest.approx(w["rng"][0], abs=MHZ_TOL)
        assert p.rng[1] == pytest.approx(w["rng"][1], abs=MHZ_TOL)
        assert [list(b) for b in p.restricted] == w["restricted"]
        assert [b.n for b in p.rx] == [b["n"] for b in w["rx"]]
        assert p.sev == w["sev"] and p.licensed == w["licensed"]
        assert bool(p.clipped) == bool(w.get("clipped"))
    assert [im.action(p) for p in got] == case["actions"]
    assert [im.lands_in(p) for p in got] == case["landsIn"]
    # metric cards
    d = case["display"]
    assert d["mN"] == str(len(got))
    assert text(d["mR"]) == str(sum(p.sev == 2 for p in got))
    assert text(d["mX"]) == str(sum(bool(p.rx) for p in got))
    # product table rows (hits only, or all)
    shown = [p for p in got if p.sev > 0 or not case["controls"]["hitsOnly"]]
    if shown:
        table = [
            [p.label, str(p.order), im.fmt_range(p.rng) + (" (cut at 40 GHz)" if p.clipped else "")]
            for p in shown
        ]
        assert [row[:3] for row in case["table"]] == table


@pytest.mark.parametrize("case", IM, ids=ids(IM))
def test_im_verdicts(case: dict[str, Any]) -> None:
    """Every product with a Part 15 source: MEASURE exactly when the page flags a restricted band,
    PASS otherwise. §15.205 / §15.209 limit the level, which the page cannot know, so no product
    is a FAIL (`coloc-measure`). Licensed-only products are INFO (`coloc-licensed-only`)."""
    radios = radios_of(case)
    cfg = im.ImConfig(harmonics=int(case["controls"]["hmax"]), im5=bool(case["controls"]["im5"]))
    run = im.evaluate(radios, cfg)
    prods = {
        c.detail["product"]: c
        for c in run.result.checks
        if c.detail["key"].startswith("im_restricted")
    }
    assert len(prods) == len(case["products"])
    for k, w in enumerate(case["products"]):
        c = prods[k]
        if all(techs()[case["radios"][i]["tech"]].licensed for i in w["srcs"]):
            assert status(c) == "INFO"
        else:
            assert status(c) == ("MEASURE" if w["sev"] == 2 else "PASS"), w["label"]
    assert not any(c.passed is False for c in prods.values())
    # page card red exactly when rfcomp has a product to measure (or a licensed-only hit)
    to_measure = sum(1 for c in prods.values() if c.measure)
    page_red = case["display"]["mR"]["cls"] == "fail"
    licensed_only_hits = sum(
        1
        for w in case["products"]
        if w["sev"] == 2 and all(techs()[case["radios"][i]["tech"]].licensed for i in w["srcs"])
    )
    assert page_red == (to_measure + licensed_only_hits > 0)
    # the verdict is FAIL only for a channel outside its band
    fails = {c.detail["key"] for c in run.result.checks if c.passed is False}
    assert fails <= {"channel"}


#: Cases whose page "In restricted bands" card is red only because of licensed-only products
#: (LTE / CBRS harmonics and LTE + CBRS intermod). rfcomp reports those as INFO.
LICENSED_ONLY_CHANGED = [
    *(
        f"edge-{t}-{pos}"
        for t in ("lteB13-10mhz", "lteB71-20mhz", "lteB2-20mhz")
        for pos in ("low", "mid", "high")
    ),
    *(f"edge-cbrs-{bw}mhz-{pos}" for bw in (20, 10) for pos in ("low", "mid", "high")),
    "licensed-b13-harmonic",
    "licensed-lte-cbrs",
]


def test_im_licensed_only_differences_are_the_known_ones() -> None:
    """Cases whose page restricted count is red but rfcomp has nothing to measure."""
    changed = []
    for case in IM:
        run = im.evaluate(
            radios_of(case),
            im.ImConfig(int(case["controls"]["hmax"]), bool(case["controls"]["im5"])),
        )
        if case["display"]["mR"]["cls"] == "fail" and not any(c.measure for c in run.result.checks):
            changed.append(case["id"])
    assert changed == LICENSED_ONLY_CHANGED


# --------------------------------------------------------------------------------------------- mpe
@pytest.mark.parametrize("case", MPE, ids=ids(MPE))
def test_mpe_matches_page(case: dict[str, Any]) -> None:
    radios = radios_of(case)
    mode, d = case["controls"]["mode"], page_d(case["controls"]["dist"])
    exp = mpe.exposure(radios, d, mode)
    w = case["res"]
    assert len(exp.rows) == len(w["rows"])
    for x, y in zip(exp.rows, w["rows"], strict=True):
        assert x.name == y["name"] and x.basis == y["basis"] and x.f == y["f"]
        assert x.ratio == pytest.approx(num(y["ratio"]), rel=REL)
        assert x.cond_mw == pytest.approx(y["condMw"], rel=REL)
        assert x.eirp_mw == pytest.approx(y["eirpMw"], rel=REL)
    assert exp.sum == pytest.approx(num(w["sum"]), rel=REL)
    assert (exp.sum <= 1) == (num(w["sum"]) <= 1)  # verdict exactly, even at the boundary
    any_sar = any(x.basis == "Measured SAR" for x in exp.rows)
    disp = case["display"]
    assert text(disp["mRes"]) == mpe.result_text(exp.sum, mode, any_sar)
    assert disp["mResN"] == mpe.result_note(exp.sum, mode, d)
    assert text(disp["mSum"]) == (js_to_fixed(exp.sum, 3) if math.isfinite(exp.sum) else "Infinity")
    md = mpe.mpe_min_distance(radios)
    assert md == pytest.approx(case["minDistanceCm"], rel=REL)
    assert disp["mMin"] == js_to_fixed(md, 1) + " cm"


@pytest.mark.parametrize(
    "case",
    [c for c in MPE if page_d(c["controls"]["dist"]) == float(c["controls"]["dist"] or "nan")],
    ids=lambda c: c["id"],
)
def test_mpe_evaluate_verdicts(case: dict[str, Any]) -> None:
    """rfcomp's checks: sum and per-radio ratio verdicts equal the page's (ratio ≤ 1)."""
    radios = radios_of(case)
    mode, d = case["controls"]["mode"], float(case["controls"]["dist"])
    run = mpe.evaluate(radios, mpe.MpeConfig(mode=mode, separation_cm=d))
    s = next(c for c in run.result.checks if c.detail["key"] == "exposure_sum")
    assert s.passed is (case["display"]["mRes"]["cls"] == "pass")
    rows = [c for c in run.result.checks if c.detail["key"] == "exposure"]
    for c, y in zip(rows, case["res"]["rows"], strict=True):
        assert c.passed is (num(y["ratio"]) <= 1)


# -------------------------------------------------------------------------------------------- plan
def plan_cfg(case: dict[str, Any]) -> plan.PlanConfig:
    k = case["controls"]
    return plan.PlanConfig(
        use=k["use"],
        separation_cm=page_d(k["dist"]),
        antenna_spacing_cm=float(k["spacing"]),
        mains=bool(k["mains"]),
        product=k["name"],
    )


@pytest.mark.parametrize("case", PLAN, ids=ids(PLAN))
def test_plan_matches_page(case: dict[str, Any]) -> None:
    radios = radios_of(case, device_class=True)
    p = plan.build(radios, plan_cfg(case))
    w = case["plan"]
    assert [(x.i, x.n, x.kind, x.label, x.why) for x in p.paths] == [
        (x["i"], x["n"], x["kind"], x["label"], x["why"]) for x in w["paths"]
    ]
    page_fields = ("test", "applies", "config", "rule", "why", "who")
    page_rows = [r for r in p.rows if not r.freq_mhz]  # MEASURE rows are rfcomp's addition
    assert [{k: getattr(r, k) for k in page_fields} for r in page_rows] == w["rows"]
    assert p.pairs == w["pairs"] and p.coloc == w["coloc"] and p.d == w["d"]
    assert p.exp is not None
    assert p.exp.sum == pytest.approx(num(w["exp"]["sum"]), rel=REL)
    assert p.exp_ok == w["expOk"]
    assert p.min_distance_cm == pytest.approx(case["minDistanceCm"], rel=REL)
    disp = case["display"]
    chg = [x for x in p.paths if x.kind != "ok"]
    assert text(disp["mCert"]) == f"{len(chg)} of {len(p.paths)}"
    assert text(disp["mSim"]) == str(p.pairs)
    assert disp["mExpN"] == f"Sum of ratios {js_to_fixed(p.exp.sum, 3)} at {plan.js_str(p.d)} cm"


@pytest.mark.parametrize("case", PLAN, ids=ids(PLAN))
def test_plan_split_checks_agree_with_paths(case: dict[str, Any]) -> None:
    """A module path is 'ok' exactly when none of rfcomp's split checks for it fails (with the
    page's co-location reason folded in through the exposure sum)."""
    radios = radios_of(case, device_class=True)
    run = plan.evaluate(radios, plan_cfg(case))
    for x in run.plan.paths:
        mine = [
            c for c in run.result.checks if c.detail.get("radio") == x.i and c.passed is not None
        ]
        if x.kind == "full":
            assert all(c.detail["key"] == "radiated_power" for c in mine)
            continue
        any_fail = any(c.passed is False for c in mine)
        coloc_reason = run.plan.coloc and radios[x.i].on and run.plan.exp_ok is False
        assert (x.kind == "chg") == (any_fail or coloc_reason), x.n
    s = next(c for c in run.result.checks if c.detail["key"] == "exposure_sum")
    assert s.passed is (case["display"]["mExp"]["cls"] == "pass")
