"""wifi24.evaluate vs the legacy wifi-24 page: every case in tests/golden/wifi24/wifi24.json.

Simulated cases use the exact JS trace; pasted cases are rebuilt from their spec (plus the page's
offset) and checked against the page's trace hash. Values must match the page within 0.01 dB /
1 kHz, and every verdict the page shows must match the corresponding check exactly, except the
intentional differences below (each asserted to still differ, so the list cannot go stale).
"""

from __future__ import annotations

import pytest
import wifi_golden as g

from rfcomp.core.result import Result
from rfcomp.core.trace import Trace
from rfcomp.limits import load
from rfcomp.techs.wifi24 import Wifi24Config, evaluate, restricted_eirp_dbm_per_mhz

DATA = g.load("wifi24", "wifi24.json")
CASES = DATA["cases"]
TRACES = g.load("wifi24", "traces.json")
DTS = load().fcc["wifi24"]["dts"]

DB = 0.01  # dB
KHZ_HZ = 1e3  # 1 kHz, in Hz

# page card → our check key. The page's lower band edge is its 2390–2400 MHz window; ours covers
# every point at or below 2400 MHz (§15.247(d)), so its value is compared via detail["windowDbc"].
CARDS = {
    "mBw": "bandwidth",
    "mPow": "power",
    "mPsd": "psd",
    "mBe": "band_edge_low",
    "mRu": "restricted_high",
    "mRl": "restricted_low",
}

# Verdicts rfcomp deliberately gives differently, with the reason (docs/MIGRATION_PLAN.md).
# Coverage differences (the page judges a partly covered restricted band; rfcomp shows N/A) are not
# listed here: test_coverage_differences_are_only_partial_spans checks them structurally.
KNOWN_DIFFERENCES = {
    "be-below2390-19p99dbc-not-judged": (
        "band_edge_low",
        "§15.247(d) covers every frequency below 2400 MHz; the page judged 2390–2400 only. A spur "
        "at 2385–2387 MHz 19.99 dBc below the peak (and above the §15.209 level) fails.",
    ),
    "span-page-view-spur-2375-fails": (
        "band_edge_low",
        "Same rule: a spur at 2375 MHz only 10 dB below the in-band level fails §15.247(d).",
    ),
    "restricted-below-0dbi-rbw1m-0p01-over": (
        "band_edge_low",
        "A spur at 2380–2382 MHz 0.01 dB over the §15.209 level is also less than 20 dBc below the "
        "in-band level, so §15.247(d) fails too (attenuation is only waived below §15.209).",
    ),
}


def _trace(case: dict) -> Trace:
    tr, k = case["trace"], case["controls"]
    if case["mode"] == "sim":
        t = g.trace(TRACES, tr["sha256"], tr["rbw"])
    else:
        t = g.trace(TRACES, tr["spec"], tr["rbw"], float(k["offset"] or 0))
    assert g.sha256(t.f, t.a) == tr["sha256"], (
        f"{case['id']}: rebuilt trace differs from the page's"
    )
    return t


def _cfg(case: dict) -> Wifi24Config:
    k = case["controls"]
    method = {
        DTS["bandEdgeDbc"]["peakMethod"]: "peak",
        DTS["bandEdgeDbc"]["averageMethod"]: "average",
    }
    gain = float(k["gain"])
    return Wifi24Config(antenna_gain_dbi=gain, band_edge_method=method[int(k["beLim"])])


def _run(case: dict) -> Result:
    return evaluate(_trace(case), _cfg(case))


def _page(display: dict, card: str) -> bool | None:
    v = display[card]
    return None if isinstance(v, str) else v["cls"] == "pass"


def test_case_count() -> None:
    assert len(CASES) == 67
    assert len({c["id"] for c in CASES}) == 67


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_matches_page(case: dict) -> None:
    r, res, display = _run(case), case["res"], case["display"]
    bw, ob, pw, psd = (r.check(k) for k in ("bandwidth", "obw", "power", "psd"))

    # --- values -----------------------------------------------------------------------------------
    assert bw.value == pytest.approx(res["bw"]["bwHz"], abs=KHZ_HZ)
    assert bw.detail["m1MHz"] == pytest.approx(res["bw"]["fL"], abs=1e-3)
    assert bw.detail["m2MHz"] == pytest.approx(res["bw"]["fR"], abs=1e-3)
    assert ob.value == pytest.approx(res["ob"]["bwHz"], abs=KHZ_HZ)
    pow_dbm = pw.value if pw.value is not None else pw.detail["measuredDbm"]
    assert pow_dbm == pytest.approx(res["pow"], abs=DB)
    assert (pw.limit if pw.limit is not None else pw.detail["limitDbm"]) == res["powLim"]
    assert psd.value == pytest.approx(res["psd"], abs=DB)
    assert psd.limit == res["psdLim"]
    window = r.check("band_edge_low").detail["windowDbc"]
    assert (window is None) == (res["beDbc"] is None)
    if window is not None:
        assert window == pytest.approx(res["beDbc"], abs=DB)
    for key, page in (("restricted_high", res["ru"]), ("restricted_low", res["rl"])):
        d = r.check(key).detail
        assert (d["worstMargin"] is None) == (page is None)
        if page is not None:
            assert d["worstMargin"] == pytest.approx(page["margin"], abs=DB)
            assert d["worstMHz"] == pytest.approx(page["at"], abs=1e-3)
            assert d["worstLimit"] == pytest.approx(page["limit"], abs=DB)

    # --- verdicts (exact) -------------------------------------------------------------------------
    diff = KNOWN_DIFFERENCES.get(case["id"])
    for card, key in CARDS.items():
        ours, page = r.check(key).passed, _page(display, card)
        if diff and diff[0] == key:
            assert ours is not page, f"{case['id']}: expected a documented difference in {key}"
        elif ours is None and page is not None and key.startswith("restricted"):
            continue  # coverage: test_coverage_differences_are_only_partial_spans
        else:
            assert ours is page, f"{case['id']}: {key} rfcomp={ours} page={page}"


def test_coverage_differences_are_only_partial_spans() -> None:
    """Where the page judged a region rfcomp shows as N/A, the region is partly covered and the
    covered points pass (a violation in the covered part would be a FAIL in rfcomp too)."""
    seen = 0
    for case in CASES:
        r = _run(case)
        for card, key in CARDS.items():
            c, page = r.check(key), _page(case["display"], card)
            if c.passed is None and page is not None and case["id"] not in KNOWN_DIFFERENCES:
                seen += 1
                assert page is True, case["id"]
                assert c.detail["covered"] is False and c.detail["worstMargin"] >= 0, case["id"]
                assert c.note and c.note.startswith("Widen the span"), case["id"]
    assert seen == 23  # 22 cases on the page's own 2370–2505 MHz view, 1 short of 2500 MHz


def test_known_differences_are_documented() -> None:
    plan = (g.GOLDEN.parents[1] / "docs" / "MIGRATION_PLAN.md").read_text(encoding="utf-8")
    for case_id in KNOWN_DIFFERENCES:
        assert case_id in plan


# --- page known-answer tests (RF.test.add), reproduced ------------------------------------------
def _case(case_id: str) -> dict:
    return next(c for c in CASES if c["id"] == case_id)


def test_kat_1_restricted_eirp() -> None:
    assert restricted_eirp_dbm_per_mhz() == pytest.approx(-41.23, abs=0.05)


def test_kat_2_channel_6_center() -> None:
    ch = load().fcc["wifi24"]["channelsUS"]
    assert ch["f1MHz"] + ch["stepMHz"] * (6 - 1) == 2437


def test_kat_3_4_ofdm20_bandwidth_and_power() -> None:
    r = _run(_case("sim-ofdm20-ch6"))
    assert 15e6 < r.check("bandwidth").value < 19e6 and r.check("bandwidth").passed
    assert r.check("power").value == pytest.approx(20, abs=0.3)


def test_kat_5_restricted_margin_moves_1db_per_db() -> None:
    a = _run(_case("sim-ofdm20-ch11-rbw1mhz")).check("restricted_high").detail["worstMargin"]
    b = _run(_case("sim-ofdm20-ch11-15dbm-rbw1mhz")).check("restricted_high").detail["worstMargin"]
    assert b - a == pytest.approx(5, abs=0.3)


def test_kat_6_channel_6_passes_both_restricted_bands() -> None:
    r = _run(_case("sim-ofdm20-ch6"))
    assert r.check("restricted_high").passed is True
    # 2310–2390 is only partly in the page's 2370–2505 view: covered points pass, verdict N/A
    lo = r.check("restricted_low")
    assert lo.passed is None and lo.detail["worstMargin"] > 0


def test_kat_7_channel_13_fails_2483p5() -> None:
    assert _run(_case("sim-ofdm20-ch13")).check("restricted_high").passed is False
