"""Hand-computed U-NII cases: page known-answer tests and every intentional difference."""

from __future__ import annotations

import numpy as np
import pytest
import wifi_golden as g

from rfcomp.core.measure import channel_power
from rfcomp.core.trace import Trace, parse_trace
from rfcomp.techs.unii import (
    UniiConfig,
    channel_geometry,
    evaluate,
    oob_limit_dbm_per_mhz,
    power_limit_dbm,
)
from rfcomp.techs.wifi24 import restricted_eirp_dbm_per_mhz

R_LIM = restricted_eirp_dbm_per_mhz()


def flat(lo_mhz: float, hi_mhz: float, in_lo: float, in_hi: float, level: float, *, rbw=1e6,
         floor=-150.0, spurs=()) -> Trace:  # fmt: skip
    """10 kHz grid; `level` on [in_lo, in_hi], floor elsewhere, then (lo, hi, level) spurs."""
    k = np.arange(round(lo_mhz * 1000), round(hi_mhz * 1000) + 1, 10)
    f = k / 1000
    a = np.where((k >= round(in_lo * 1000)) & (k <= round(in_hi * 1000)), level, floor)
    for s_lo, s_hi, s_lv in spurs:
        a = np.where((k >= round(s_lo * 1000)) & (k <= round(s_hi * 1000)), s_lv, a)
    return Trace(f=f, a=a.astype(float), rbw=rbw)


def cfg(ch: int, w: int = 20, cls: str = "client", gain: float = 3, **kw) -> UniiConfig:
    return UniiConfig(antenna_gain_dbi=gain, device_class=cls, channel=ch, width_mhz=w, **kw)


# --- page known-answer tests ------------------------------------------------------------------
def test_kat_power_formula() -> None:
    assert power_limit_dbm("U-NII-2A", "any", 10) == pytest.approx(21, abs=1e-12)
    assert power_limit_dbm("U-NII-2A", "any", 22) == 24  # 250 mW cap


def test_kat_unii3_mask_50mhz() -> None:
    assert oob_limit_dbm_per_mhz(5725 - 50, "U-NII-3") == pytest.approx(-8.5, abs=1e-12)
    assert oob_limit_dbm_per_mhz(5850 + 50, "U-NII-3") == pytest.approx(-8.5, abs=1e-12)


def test_kat_channel_36_center() -> None:
    assert channel_geometry(36, 20) == ("U-NII-1", 5180, 5170, 5190)


def test_kat_unii2c_ch100_passes_and_tpc_at_25dbm() -> None:
    # 18 dBm over 18 MHz in ch 100 (5490–5510), 1 MHz RBW, 3 dBi: power, PSD and OOB pass
    t = flat(5440, 5730, 5491, 5509, 18 - 10 * np.log10(18), rbw=1e6)
    r = evaluate(t, cfg(100))
    assert r.check("power").value == pytest.approx(18, abs=0.3)
    assert r.check("power").passed and r.check("psd").passed
    assert r.check("oob_low").passed and r.check("oob_high").passed
    assert r.check("tpc").detail["required"] is False
    # 25 dBm + 3 dBi = 28 dBm EIRP: TPC required, reported as information
    t25 = Trace(f=t.f, a=t.a + 7, rbw=t.rbw)
    tpc = evaluate(t25, cfg(100)).check("tpc")
    assert tpc.detail["required"] is True and tpc.passed is None


# --- channel geometry ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("ch", "w", "msg"),
    [(144, 20, "straddles"), (50, 160, "straddles"), (169, 20, "U-NII-4"), (28, 20, "not in")],
)
def test_out_of_scope_channels_raise(ch: int, w: int, msg: str) -> None:
    with pytest.raises(ValueError, match=msg):
        channel_geometry(ch, w)


@pytest.mark.parametrize(
    ("ch", "sb", "margin_khz"), [(32, "U-NII-1", -10_000), (68, "U-NII-2A", -10_000)]
)
def test_containment_fails_for_channel_outside_subband(ch: int, sb: str, margin_khz: float) -> None:
    assert channel_geometry(ch, 40)[0] == sb
    fc = 5000 + 5 * ch
    r = evaluate(flat(fc - 60, fc + 60, fc - 19, fc + 19, 0), cfg(ch, 40))
    c = r.check("channel_containment")
    assert c.passed is False and c.margin == pytest.approx(margin_khz)
    assert r.verdict == "FAIL"


def test_containment_passes_inside() -> None:
    c = evaluate(flat(5120, 5240, 5171, 5189, 0), cfg(36)).check("channel_containment")
    # min(5170 − 5150, 5250 − 5190) = 20 MHz
    assert c.passed is True and c.margin == pytest.approx(20_000)


# --- power: exact comparison --------------------------------------------------------------------
def test_power_exactly_at_limit_passes_and_0p01_over_fails() -> None:
    t = flat(5120, 5240, 5171, 5189, 0)
    lim = 24.0  # client, 3 dBi
    a = t.a + (lim - channel_power(t.f, t.a, 1e6, 5150, 5250))
    while channel_power(t.f, a, 1e6, 5150, 5250) > lim:
        a = np.nextafter(a, -np.inf)
    at = evaluate(Trace(f=t.f, a=a, rbw=1e6), cfg(36)).check("power")
    assert at.limit == lim and at.value == pytest.approx(lim, abs=1e-12) and at.passed is True
    over = evaluate(Trace(f=t.f, a=a + 0.01, rbw=1e6), cfg(36)).check("power")
    assert over.passed is False and over.margin == pytest.approx(-0.01, abs=1e-9)


def test_power_limit_reduced_above_6dbi() -> None:
    t = flat(5120, 5240, 5171, 5189, 0)
    assert evaluate(t, cfg(36, gain=9)).check("power").limit == 21
    assert evaluate(t, cfg(36, gain=9)).check("psd").limit == 8


def test_power_na_when_ebw_clipped() -> None:
    # signal fills the span: 26 dB points not found → N/A (U-NII-2A limit depends on B)
    t = flat(5265, 5275, 5265, 5275, 0)
    c = evaluate(t, cfg(56, cls="client")).check("power")
    assert c.passed is None and c.value is None and "Widen" in (c.note or "")


# --- out-of-band coverage -----------------------------------------------------------------------
def test_oob_no_points_is_na() -> None:
    c = evaluate(flat(5480, 5560, 5491, 5509, 0), cfg(100)).check("oob_low")
    assert c.passed is None and c.note == "Widen the span to cover 5469–5470 MHz."


def test_oob_partial_pass_is_na_but_partial_violation_fails() -> None:
    # starts at 5469.5: covers only half of the 1 MHz below 5470
    ok = evaluate(flat(5469.5, 5560, 5491, 5509, 0), cfg(100, gain=0)).check("oob_low")
    assert ok.passed is None and ok.detail["covered"] is False
    bad = evaluate(
        flat(5469.5, 5560, 5491, 5509, 0, spurs=[(5469.6, 5469.6, -26.99)]), cfg(100, gain=0)
    ).check("oob_low")
    assert bad.passed is False and bad.margin == pytest.approx(-0.01, abs=1e-9)
    assert bad.note.startswith("Partial span")


def test_unii3_mask_boundary() -> None:
    # 15 MHz below 5725: mask 15.6 + (10 − 15.6)·(10/20) = 12.8 dBm/MHz
    lim = oob_limit_dbm_per_mhz(5710, "U-NII-3")
    assert lim == pytest.approx(12.8, abs=1e-12)
    base = flat(5600, 5800, 5776, 5794, 0, spurs=[(5710, 5710, 12.8)])
    c = evaluate(base, cfg(157, gain=0)).check("oob_low")
    assert c.passed is True and c.detail["worstMHz"] == 5710
    over = flat(5600, 5800, 5776, 5794, 0, spurs=[(5710, 5710, 12.81)])
    assert evaluate(over, cfg(157, gain=0)).check("oob_low").passed is False


# --- restricted bands ---------------------------------------------------------------------------
def test_restricted_partial_is_na_and_full_coverage_passes() -> None:
    part = evaluate(flat(5140, 5260, 5171, 5189, -10), cfg(36)).check("restricted_4500_5150")
    assert part.passed is None and part.note == "Widen the span to cover 4500–5150 MHz."
    full = evaluate(flat(4490, 5260, 5171, 5189, -10), cfg(36)).check("restricted_4500_5150")
    assert full.passed is True and full.limit == R_LIM


def test_restricted_partial_violation_fails() -> None:
    t = flat(5140, 5260, 5171, 5189, -10, spurs=[(5145, 5145, R_LIM - 3 + 0.01)])
    c = evaluate(t, cfg(36)).check("restricted_4500_5150")  # 3 dBi
    assert c.passed is False and c.margin == pytest.approx(-0.01, abs=1e-9)


def test_restricted_excludes_the_oob_region_edge() -> None:
    # 5350 MHz is the U-NII-2A band edge: in the out-of-band region, not judged as restricted
    t = flat(5300, 5470, 5311, 5329, -10, spurs=[(5350, 5350, 0)])
    c = evaluate(t, cfg(64)).check("restricted_5350_5460")
    assert c.detail["worstMHz"] != 5350


# --- restricted bands: both §15.35(b) detectors ---------------------------------------------------
R_PEAK = restricted_eirp_dbm_per_mhz(detector="peak")


def ch64(spur_eirp: float) -> Trace:
    """Channel 64 with one spur in 5350–5460 at `spur_eirp` dBm/MHz EIRP (1 MHz RBW, 3 dBi)."""
    return flat(5300, 5470, 5311, 5329, -10, spurs=[(5400, 5400, spur_eirp - 3)])


def test_unii_average_detector_peak_check_needs_a_trace() -> None:
    r = evaluate(ch64(R_LIM - 1), cfg(64))
    assert r.check("restricted_5350_5460").passed is True
    pk = r.check("restricted_5350_5460_peak")
    assert pk.passed is None and pk.na and "--peak-trace FILE" in (pk.note or "")


@pytest.mark.parametrize(("delta", "passed"), [(-1e-9, True), (0.01, False)])
def test_unii_peak_boundary(delta: float, passed: bool) -> None:
    c = evaluate(ch64(R_PEAK + delta), cfg(64, detector="peak")).check("restricted_5350_5460_peak")
    assert c.passed is passed and c.limit == pytest.approx(R_PEAK)
    assert c.margin == pytest.approx(-delta, abs=1e-8)


def test_unii_peak_trace_bounds_the_average() -> None:
    at = evaluate(ch64(R_LIM - 1e-9), cfg(64, detector="peak")).check("restricted_5350_5460")
    assert at.passed is True and at.detail["source"] == "peak-bound"
    over = evaluate(ch64(R_LIM + 0.01), cfg(64, detector="peak")).check("restricted_5350_5460")
    assert over.passed is None and over.na and "--average-trace FILE" in (over.note or "")


@pytest.mark.parametrize(("delta", "passed"), [(-1e-9, True), (0.01, False)])
def test_unii_average_trace_boundary(delta: float, passed: bool) -> None:
    r = evaluate(ch64(R_LIM + 10), cfg(64, detector="peak"), average_trace=ch64(R_LIM + delta))
    c = r.check("restricted_5350_5460")
    assert c.passed is passed and c.detail["source"] == "average-trace"
    assert c.margin == pytest.approx(-delta, abs=1e-8)


# --- elevation EIRP (outdoor AP) ---------------------------------------------------------------
def test_elevation_eirp() -> None:
    t = flat(5120, 5240, 5171, 5189, 0)
    na = evaluate(t, cfg(36, cls="apOutdoor")).check("elevation_eirp")
    assert na.passed is None and "--eirp-above-30deg" in (na.note or "") and na.review
    assert (
        evaluate(t, cfg(36, cls="apOutdoor", eirp_above_30deg_dbm=21))
        .check("elevation_eirp")
        .passed
    )
    over = evaluate(t, cfg(36, cls="apOutdoor", eirp_above_30deg_dbm=21.01)).check("elevation_eirp")
    assert over.passed is False
    with pytest.raises(KeyError):
        evaluate(t, cfg(36, cls="client")).check("elevation_eirp")


# --- TPC / DFS ----------------------------------------------------------------------------------
def test_tpc_at_27dbm_eirp_is_information_not_failure() -> None:
    t = flat(5440, 5560, 5491, 5509, 0)
    p = channel_power(t.f, t.a, 1e6, 5470, 5725)
    t27 = Trace(f=t.f, a=t.a + (24 - p), rbw=1e6)
    r = evaluate(t27, cfg(100, gain=3))
    tpc = r.check("tpc")
    assert tpc.value == pytest.approx(27, abs=1e-9) and tpc.passed is None
    assert tpc.detail["required"] is (tpc.value >= 27)
    assert all(c.passed is not False for c in r.checks if c.detail["key"] in ("tpc", "dfs"))


def test_dfs_threshold() -> None:
    t = flat(5440, 5560, 5491, 5509, -20)
    low = evaluate(t, cfg(100)).check("dfs")
    assert low.value == -62 and low.detail["lowPower"] is True
    high = evaluate(Trace(f=t.f, a=t.a + 30, rbw=1e6), cfg(100)).check("dfs")
    assert high.value == -64
    assert evaluate(flat(5120, 5240, 5171, 5189, 0), cfg(36)).check("dfs").value is None


# --- CSV round-trip and check shape ---------------------------------------------------------------
def test_csv_round_trip_of_injected_trace() -> None:
    data, traces = g.load("unii", "unii.json"), g.load("unii", "traces.json")
    case = next(c for c in data["cases"] if c["id"] == "oob-unii1-below-restricted-at-limit")
    t = g.trace(traces, case["trace"]["sha256"], case["trace"]["rbw"])
    back = parse_trace(g.to_csv(t.f, t.a), "auto", 0)
    assert np.array_equal(back.f, t.f) and np.array_equal(back.a, t.a)
    c = UniiConfig(antenna_gain_dbi=float(case["controls"]["gain"]),
                   device_class=case["controls"]["cls"], channel=int(case["controls"]["ch"]),
                   width_mhz=int(case["controls"]["bw"]))  # fmt: skip
    assert evaluate(Trace(f=back.f, a=back.a, rbw=t.rbw), c) == evaluate(t, c)


def test_every_evaluated_check_carries_value_limit_margin_verdict_cite() -> None:
    r = evaluate(flat(4490, 5470, 5171, 5189, 0), cfg(36, cls="apOutdoor", eirp_above_30deg_dbm=20))
    assert len(r.evaluated) >= 7
    for c in r.evaluated:
        assert c.value is not None and c.limit is not None and c.margin is not None
        assert isinstance(c.passed, bool) and c.cite.startswith("47 CFR §")
    for c in r.checks:
        assert c.cite.startswith(("47 CFR §", "ISED"))
