"""unii.evaluate vs the legacy wifi-unii page: every case in tests/golden/unii/unii.json.

Traces are rebuilt exactly (page simulations stored as arrays, injected traces from their spec) and
checked against the captured SHA-256. Values must match the page within 0.01 dB / 1 kHz, and every
pass/fail the page shows must match the corresponding rfcomp check exactly, except the documented
differences in KNOWN_DIFFERENCES (docs/MIGRATION_PLAN.md, "Intentional differences").
"""

from __future__ import annotations

from pathlib import Path

import pytest
import wifi_golden as g

from rfcomp.core.result import Check, Result
from rfcomp.techs.unii import UniiConfig, evaluate, oob_limit_dbm_per_mhz, power_limit_dbm

DATA = g.load("unii", "unii.json")
CASES = DATA["cases"]
TRACES = g.load("unii", "traces.json")
LIMIT_ROWS = g.load("unii", "oob_limits.json")

DB = 0.01  # dB
KHZ_HZ = 1e3  # 1 kHz, in Hz
KHZ_MHZ = 1e-3  # 1 kHz, in MHz

_PARTIAL = (
    "oob",
    "The page passes out-of-band on whatever points the trace has. rfcomp judges each restricted "
    "band separately and needs the whole band (e.g. 4500–5150 MHz) in the trace: a partly covered "
    "band with no violation is N/A, never PASS.",
)
# Cases where rfcomp deliberately gives a different verdict from the page. Each entry is asserted to
# still differ, so the list cannot go stale.
KNOWN_DIFFERENCES: dict[str, tuple[str, str]] = {
    case_id: _PARTIAL
    for case_id in (
        "page-test-1",
        "page-test-2",
        "page-test-3",
        "page-test-4",
        "page-test-5",
        "page-test-6",
        "page-test-7",
        "page-test-8",
        "sim-U-NII-1-client-20mhz-ch36",
        "sim-U-NII-1-client-40mhz-ch38",
        "sim-U-NII-1-apIndoor-20mhz-ch36",
        "sim-U-NII-1-apIndoor-40mhz-ch38",
        "sim-U-NII-1-apOutdoor-20mhz-ch36",
        "sim-U-NII-1-apOutdoor-40mhz-ch38",
        "sim-U-NII-2A-any-40mhz-ch54",
        "sim-U-NII-2C-any-20mhz-ch100",
        "sim-U-NII-2C-any-40mhz-ch102",
        "sim-U-NII-1-20mhz-lowest-ch36",
        "sim-U-NII-2A-20mhz-highest-ch64",
        "sim-U-NII-2C-20mhz-lowest-ch100",
        "power-unii1-client-at-limit",
        "power-unii1-client-0p01-over",
        "power-unii1-apOutdoor-at-limit",
        "power-unii1-apOutdoor-0p01-over",
        "psd-unii1-apIndoor-17-at-limit",
        "psd-unii1-apIndoor-17-0p01-over",
        "oob-unii2c-below-flat-at-limit",
        "oob-unii1-below-restricted-at-limit",
        "oob-unii2a-above-restricted-at-limit",
        "tpc-unii2c-eirp-27",
        "tpc-unii2c-eirp-26p99",
        "dfs-unii2c-eirp-23",
        "dfs-unii2c-eirp-22p99",
        "span-partial-restricted-judged",
    )
}


def _cfg(case: dict) -> UniiConfig:
    k = case["controls"]
    # 'any' sub-bands: the limit does not depend on the class; any valid class gives the same result
    cls = k["cls"] if k["cls"] != "any" else "client"
    return UniiConfig(
        antenna_gain_dbi=float(k["gain"]),
        device_class=cls,
        channel=int(k["ch"]),
        width_mhz=int(k["bw"]),
    )


def _run(case: dict) -> Result:
    tr = case["trace"]
    t = g.trace(TRACES, tr["sha256"], tr["rbw"])
    assert g.sha256(t.f, t.a) == tr["sha256"], "rebuilt trace differs from the page's"
    return evaluate(t, _cfg(case))


def _page(display: dict, card: str) -> bool | None:
    v = display[card]
    return None if isinstance(v, str) else v["cls"] == "pass"


def _regions(r: Result) -> list[Check]:
    """Out-of-band and restricted checks the page judges (average limit; the page has no peak
    restricted-band check, so the `_peak` checks are left out)."""
    return [
        c
        for c in r.checks
        if str(c.detail["key"]).startswith(("oob_", "restricted_"))
        and not str(c.detail["key"]).endswith("_peak")
    ]


def _oob_verdict(r: Result) -> bool | None:
    """rfcomp's out-of-band checks folded into the page's single card.

    FAIL if any fails; N/A if a region the trace reaches is N/A; PASS otherwise. Regions with no
    trace points are left out, as the page leaves them out.
    """
    judged = [c for c in _regions(r) if c.detail["worstMargin"] is not None]
    if not judged:
        return None
    if any(c.passed is False for c in judged):
        return False
    return None if any(c.passed is None for c in judged) else True


def test_case_count() -> None:
    assert len(CASES) == 93
    assert len({c["id"] for c in CASES}) == 93


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_matches_page(case: dict) -> None:
    res, display = case["res"], case["display"]
    r = _run(case)
    ebw, ob, pw, psd, tpc = (r.check(k) for k in ("ebw", "obw", "power", "psd", "tpc"))

    # --- values -----------------------------------------------------------------------------
    assert ebw.value == pytest.approx(res["ebw"]["bwHz"], abs=KHZ_HZ)
    assert ebw.detail["m1MHz"] == pytest.approx(res["ebw"]["fL"], abs=KHZ_MHZ)
    assert ebw.detail["m2MHz"] == pytest.approx(res["ebw"]["fR"], abs=KHZ_MHZ)
    assert ebw.detail["bMHz"] == pytest.approx(res["B"], abs=KHZ_MHZ)
    assert ebw.detail["clipped"] is res["ebw"]["clipped"]
    assert ob.value == pytest.approx(res["ob"]["bwHz"], abs=KHZ_HZ)
    pow_dbm = pw.value if pw.value is not None else pw.detail["measuredDbm"]
    assert pow_dbm == pytest.approx(res["pow"], abs=DB)
    pow_lim = pw.limit if pw.limit is not None else pw.detail["limitDbm"]
    assert pow_lim == pytest.approx(res["powLim"], abs=DB)
    assert psd.value == pytest.approx(res["psd"], abs=DB)
    assert psd.limit == pytest.approx(res["psdLim"], abs=DB)
    assert psd.detail["refHz"] == res["psdRef"]
    assert tpc.value == pytest.approx(res["eirp"], abs=DB)
    margins = [c.detail["worstMargin"] for c in _regions(r) if c.detail["worstMargin"] is not None]
    if res["oob"] is None:
        assert margins == []
    else:
        assert min(margins) == pytest.approx(res["oob"]["margin"], abs=DB)

    # --- verdicts (exact) -------------------------------------------------------------------
    verdicts = {
        "power": (pw.passed, _page(display, "mPow")),
        "psd": (psd.passed, _page(display, "mPsd")),
        "oob": (_oob_verdict(r), _page(display, "mOob")),
    }
    if res["sbKey"] == "U-NII-3":
        verdicts["bandwidth"] = (r.check("bandwidth").passed, _page(display, "mEbw"))
        assert r.check("bandwidth").value == pytest.approx(res["bw6"]["bwHz"], abs=KHZ_HZ)
    else:
        assert _page(display, "mEbw") is None
        assert all(c.detail["key"] != "bandwidth" for c in r.checks)
    diff = KNOWN_DIFFERENCES.get(case["id"])
    for key, (ours, page) in verdicts.items():
        if diff and diff[0] == key:
            assert ours is not page, f"{case['id']}: expected a documented difference in {key}"
        else:
            assert ours is page, f"{case['id']}: {key} rfcomp={ours} page={page}"

    # TPC: the page turns the EIRP card red; rfcomp reports the requirement as information
    assert tpc.passed is None and tpc.sense == "info"
    assert tpc.detail["required"] is res["tpc"]


def test_known_differences_only_partial_coverage() -> None:
    """Every page PASS that rfcomp does not pass is a partly covered restricted band (N/A)."""
    for case in CASES:
        if case["id"] not in KNOWN_DIFFERENCES:
            continue
        r = _run(case)
        na = [c for c in _regions(r) if c.passed is None and c.detail["worstMargin"] is not None]
        assert na and all(not c.detail["covered"] for c in na), case["id"]
        assert all(str(c.detail["key"]).startswith("restricted_") for c in na), case["id"]


def test_known_differences_are_documented() -> None:
    plan = (Path(__file__).parents[1] / "docs" / "MIGRATION_PLAN.md").read_text(encoding="utf-8")
    assert "test_known_differences_only_partial_coverage" in plan
    assert "tpc-unii2c-eirp-27" in plan


@pytest.mark.parametrize(
    "row",
    LIMIT_ROWS["oobLimit"],
    ids=[f"{r['subband']}-{r['fMHz']}" for r in LIMIT_ROWS["oobLimit"]],
)
def test_oob_limit_rows(row: dict) -> None:
    got = oob_limit_dbm_per_mhz(row["fMHz"], row["subband"])
    if row["limitDbmPerMHz"] is None:
        assert got is None
    else:
        assert got == pytest.approx(row["limitDbmPerMHz"], abs=1e-9)


@pytest.mark.parametrize(
    "row",
    LIMIT_ROWS["powerLimit"],
    ids=[f"{r['subband']}-{r['cls']}-{r['B']}" for r in LIMIT_ROWS["powerLimit"]],
)
def test_power_limit_rows(row: dict) -> None:
    assert power_limit_dbm(row["subband"], row["cls"], row["B"]) == pytest.approx(
        row["limitDbm"], abs=1e-9
    )
