"""Hand-computed tests for techs/wifi24.py: the intentional differences from the legacy page and the
boundaries the page does not judge (docs/MIGRATION_PLAN.md, "Intentional differences")."""

from __future__ import annotations

import math

import numpy as np
import pydantic
import pytest
import wifi_golden as g

from rfcomp.core.trace import Trace, parse_trace
from rfcomp.techs.wifi24 import Wifi24Config, evaluate, restricted_eirp_dbm_per_mhz

R209 = restricted_eirp_dbm_per_mhz()  # ≈ −41.2276 dBm/MHz EIRP


def grid(lo_mhz: float, hi_mhz: float, step_khz: int) -> np.ndarray:
    k = np.arange(round(lo_mhz * 1000), round(hi_mhz * 1000) + 1, step_khz)
    return k / 1000


def rect(f: np.ndarray, lo: float, hi: float, level: float, floor: float = -100.0) -> np.ndarray:
    return np.where((f >= lo) & (f <= hi), level, floor).astype(float)


def run(
    f: np.ndarray,
    a: np.ndarray,
    gain: float = 2.0,
    rbw: float = 100e3,
    average_trace: Trace | None = None,
    peak_trace: Trace | None = None,
    **kw: object,
):
    return evaluate(
        Trace(f=f, a=a, rbw=rbw),
        Wifi24Config(antenna_gain_dbi=gain, **kw),
        average_trace=average_trace,
        peak_trace=peak_trace,
    )


def ch6(span=(2300, 2510), step=50, level=-10.0) -> tuple[np.ndarray, np.ndarray]:
    """Channel 6, 20 MHz flat at `level` dBm/RBW, both restricted bands covered."""
    f = grid(*span, step)
    return f, rect(f, 2427, 2447, level)


# --- configuration --------------------------------------------------------------------------------
def test_antenna_gain_is_required() -> None:
    with pytest.raises(pydantic.ValidationError):
        Wifi24Config()  # type: ignore[call-arg]


def test_every_evaluated_check_has_value_limit_margin_verdict_cite() -> None:
    f, a = ch6()
    r = run(f, a)
    assert [c.detail["key"] for c in r.checks] == [
        "bandwidth",
        "obw",
        "power",
        "psd",
        "band_edge_low",
        "band_edge_high",
        "restricted_high",
        "restricted_high_peak",
        "restricted_low",
        "restricted_low_peak",
        "bw_containment",
    ]
    for c in r.evaluated:
        assert c.value is not None and c.limit is not None and c.margin is not None
        assert isinstance(c.passed, bool) and c.cite.startswith("47 CFR §")
    assert r.verdict == "PASS"


# --- §15.247(d) above 2483.5 MHz (not judged by the page) -----------------------------------------
@pytest.mark.parametrize(("method", "req"), [("peak", 20), ("average", 30)])
def test_band_edge_high_boundary(method: str, req: int) -> None:
    """In-band 0 dBm; a spur at 2500–2505 MHz (outside the restricted band, far above §15.209)."""
    f = grid(2300, 2510, 50)
    for lvl, ok in ((-req, True), (-req + 0.01, False)):
        a = rect(f, 2427, 2447, 0.0)
        a[(f >= 2500.05) & (f <= 2505)] = lvl
        c = run(f, a, band_edge_method=method).check("band_edge_high")
        assert c.value == pytest.approx(req - (0 if ok else 0.01), abs=1e-12)
        assert c.limit == req and c.passed is ok
        assert c.detail["worstMHz"] == pytest.approx(2500.05)


def test_band_edge_low_covers_below_2390() -> None:
    """The page window is 2390–2400 MHz; §15.247(d) applies below 2390 too."""
    f, a = ch6()
    a[(f >= 2385) & (f <= 2387)] = -29.99  # 19.99 dBc, EIRP −29.99 + 10 + 2 ≫ §15.209
    c = run(f, a).check("band_edge_low")
    assert c.passed is False and c.value == pytest.approx(19.99)
    assert c.detail["windowDbc"] == pytest.approx(90.0)  # the page's 2390–2400 window is clean


def test_band_edge_requirement_capped_at_15209_level() -> None:
    """§15.247(d): attenuation below the §15.209 level is not required. With RBW 1 MHz and 0 dBi the
    floor is R209 in trace units; a −30 dBm in-band level needs only −30 − R209 ≈ 11.23 dBc."""
    f, a = ch6(level=-30.0)
    a[(f >= 2394) & (f <= 2396)] = R209  # exactly the §15.209 level: 11.23 dBc
    c = run(f, a, gain=0.0, rbw=1e6).check("band_edge_low")
    assert c.limit == pytest.approx(-30 - R209) and c.limit < 20
    assert c.passed is True and c.margin == 0
    assert "§15.209" in (c.note or "")
    a[(f >= 2394) & (f <= 2396)] = R209 + 0.01
    assert run(f, a, gain=0.0, rbw=1e6).check("band_edge_low").passed is False


# --- coverage: N/A, never a PASS on partial data --------------------------------------------------
def test_band_edge_needs_100khz_past_the_edge() -> None:
    f = grid(2420, 2483.55, 50)  # 50 kHz past 2483.5: short of the 100 kHz reference
    a = rect(f, 2427, 2447, 0.0)
    c = run(f, a).check("band_edge_high")
    assert c.passed is None and c.value is None
    assert c.note == "Widen the span to cover 2483.5–2483.6 MHz."
    f = grid(2420, 2483.6, 50)
    assert run(f, rect(f, 2427, 2447, 0.0)).check("band_edge_high").passed is True


def test_no_out_of_band_points_is_na() -> None:
    f = grid(2420, 2455, 50)
    r = run(f, rect(f, 2427, 2447, -20.0))
    for key in ("band_edge_low", "band_edge_high", "restricted_high", "restricted_low"):
        c = r.check(key)
        assert c.passed is None and c.value is None and c.note.startswith("Widen the span"), key
    assert r.verdict == "PASS"  # N/A does not fail, and nothing passes by default


def test_partial_restricted_band_is_na_when_clean_and_fail_when_not() -> None:
    f = grid(2370, 2505, 50)  # covers 2370–2390 of 2310–2390
    a = rect(f, 2427, 2447, -20.0)
    c = run(f, a, rbw=1e6).check("restricted_low")
    assert c.passed is None and c.note == "Widen the span to cover 2310–2390 MHz."
    assert c.detail["worstMargin"] > 0 and c.detail["covered"] is False
    a[(f >= 2375) & (f <= 2376)] = -50.0  # EIRP −48: passes −41.23
    assert run(f, a, rbw=1e6).check("restricted_low").passed is None
    a[(f >= 2375) & (f <= 2376)] = -40.0  # EIRP −38: fails, whatever the coverage
    c = run(f, a, rbw=1e6).check("restricted_low")
    assert c.passed is False and c.margin == pytest.approx(R209 + 38)
    assert c.note == "Partial span; Widen the span to cover 2310–2390 MHz."


def test_restricted_conversion_rbw_and_gain() -> None:
    """EIRP/MHz = level + 10·log10(1 MHz / RBW) + gain: −50 dBm/100 kHz at 5 dBi = −35 dBm/MHz."""
    f, a = ch6(level=-30.0)
    a[(f >= 2490) & (f <= 2492)] = -50.0
    c = run(f, a, gain=5.0, rbw=100e3).check("restricted_high")
    assert c.value == pytest.approx(-35.0) and c.limit == pytest.approx(R209)
    assert c.passed is False and c.unit == "dBm/MHz"


# --- restricted bands: both §15.35(b) detectors ---------------------------------------------------
R35 = restricted_eirp_dbm_per_mhz(detector="peak")  # ≈ −21.2276 dBm/MHz EIRP
BANDS = {"restricted_high": 2490.0, "restricted_low": 2350.0}
TO_TRACE = -10.0 - 2.0  # EIRP/MHz → dBm/100 kHz at 2 dBi: − 10·log10(1 MHz / 100 kHz) − gain


def spur(at: float, eirp: float, level: float = -30.0) -> tuple[np.ndarray, np.ndarray]:
    f, a = ch6(level=level)
    a[np.isclose(f, at)] = eirp + TO_TRACE
    return f, a


def test_detector_limits() -> None:
    assert R209 == pytest.approx(-41.23, abs=0.005) and R35 == pytest.approx(-21.23, abs=0.005)
    assert R35 - R209 == pytest.approx(20.0)  # §15.35(b): peak limit 20 dB above the average


@pytest.mark.parametrize("key", BANDS)
def test_average_detector_judges_average_and_peak_needs_a_trace(key: str) -> None:
    f, a = ch6()
    r = run(f, a)
    avg, pk = r.check(key), r.check(f"{key}_peak")
    assert avg.passed is True and avg.limit == pytest.approx(R209)
    assert avg.label.endswith("(EIRP, average)") and avg.detail["source"] == "main"
    assert pk.passed is None and pk.na and pk.label.endswith("(EIRP, peak)")
    assert "needs a peak-detector trace (--peak-trace FILE or rerun with --detector peak)" in (
        pk.note or ""
    )
    assert pk.cite.endswith("§15.35(b)") and pk.detail["limitDbmPerMHz"] == pytest.approx(R35)
    assert r == run(f, a, detector="average")


@pytest.mark.parametrize("key", BANDS)
@pytest.mark.parametrize(("delta", "passed"), [(-1e-9, True), (0.01, False)])
def test_peak_detector_peak_boundary(key: str, delta: float, passed: bool) -> None:
    f, a = spur(BANDS[key], R35 + delta)
    c = run(f, a, detector="peak").check(f"{key}_peak")
    assert c.limit == pytest.approx(R35) and c.passed is passed
    assert c.margin == pytest.approx(-delta, abs=1e-8) and c.cite.endswith("§15.35(b)")


@pytest.mark.parametrize("key", BANDS)
def test_peak_trace_within_average_limit_passes_average(key: str) -> None:
    f, a = spur(BANDS[key], R209 - 1e-9)
    r = run(f, a, detector="peak")
    c = r.check(key)
    assert c.passed is True and c.limit == pytest.approx(R209)
    assert c.margin == pytest.approx(0, abs=1e-8) and c.detail["source"] == "peak-bound"
    assert "average cannot exceed the peak" in (c.note or "")


@pytest.mark.parametrize("key", BANDS)
def test_peak_trace_over_average_limit_is_na_never_pass(key: str) -> None:
    f, a = spur(BANDS[key], R209 + 0.01)
    r = run(f, a, detector="peak")
    c = r.check(key)
    assert c.passed is None and c.na and c.value is None
    assert "needs an average-detector trace (--average-trace FILE or rerun with --detector " in (
        c.note or ""
    )
    assert r.check(f"{key}_peak").passed is True  # 20 dB under the peak limit
    assert c in [x for x in r.checks if x.passed is None]  # named in the overall line


def test_two_traces_judge_both_detectors() -> None:
    fp, ap = spur(2490.0, R209 + 5)  # peak trace: over the average limit, under the peak limit
    for avg_eirp, passed in ((R209 - 1e-9, True), (R209 + 0.01, False)):
        fa, aa = spur(2490.0, avg_eirp)
        r = run(fp, ap, detector="peak", average_trace=Trace(f=fa, a=aa, rbw=100e3))
        c = r.check("restricted_high")
        assert c.passed is passed and c.detail["source"] == "average-trace"
        assert r.check("restricted_high_peak").passed is True
    fa, aa = spur(2490.0, R35 - 10)  # average main trace; peak trace 0.01 over the peak limit
    fp, ap = spur(2490.0, R35 + 0.01)
    r = run(fa, aa, peak_trace=Trace(f=fp, a=ap, rbw=100e3))
    pk = r.check("restricted_high_peak")
    assert pk.passed is False and pk.detail["source"] == "peak-trace"
    assert r.check("restricted_high").passed is False  # −31 dBm/MHz average


def test_second_trace_uses_its_own_rbw() -> None:
    fp, ap = spur(2490.0, R209 + 5)
    fa = grid(2300, 2510, 10)
    aa = rect(fa, 2427, 2447, -30.0, floor=-200.0)
    aa[np.isclose(fa, 2490.0)] = R209 - 0.5 - 20.0 - 2.0  # 10 kHz RBW: − 10·log10(1 MHz/10 kHz)
    r = run(fp, ap, detector="peak", average_trace=Trace(f=fa, a=aa, rbw=10e3))
    c = r.check("restricted_high")
    assert c.value == pytest.approx(R209 - 0.5) and c.detail["rbwHz"] == 10e3


def test_second_trace_must_be_the_other_detector() -> None:
    f, a = ch6()
    with pytest.raises(ValueError, match="already the average-detector trace"):
        run(f, a, average_trace=Trace(f=f, a=a, rbw=100e3))
    with pytest.raises(ValueError, match="already the peak-detector trace"):
        run(f, a, detector="peak", peak_trace=Trace(f=f, a=a, rbw=100e3))


def test_peak_detector_keeps_average_band_edge_floor() -> None:
    """The §15.247(d) floor stays at the §15.209 average level whatever the detector."""
    f, a = ch6(level=-30.0)
    assert (
        run(f, a, detector="peak").check("band_edge_low").limit
        == run(f, a).check("band_edge_low").limit
    )


def test_detector_value_is_validated() -> None:
    with pytest.raises(pydantic.ValidationError):
        Wifi24Config(antenna_gain_dbi=0, detector="quasi-peak")


# --- conducted power and PSD ----------------------------------------------------------------------
def test_power_clipped_signal_is_na_unless_already_over() -> None:
    f = grid(2430, 2440, 10)  # inside a 20 MHz signal: the 6 dB points are off the span
    r = run(f, np.full(len(f), -10.0))
    p = r.check("power")
    assert r.check("bandwidth").detail["clipped"] is True
    assert p.passed is None and p.note.startswith("Widen the span")
    r = run(f, np.full(len(f), 15.0))  # 15 dBm/100 kHz over 10 MHz = 35 dBm > 30
    p = r.check("power")
    assert p.passed is False and p.value == pytest.approx(35.0, abs=0.01)
    assert p.note == "Partial span: power is a lower bound and already over the limit."


def test_gain_reduction_and_cites() -> None:
    f, a = ch6()
    r = run(f, a, gain=12.0)  # 6 dB over 6 dBi
    assert r.check("power").limit == 24 and r.check("psd").limit == 2
    assert r.check("power").cite == "47 CFR §15.247(b)(3), §15.247(b)(4)"
    assert run(f, a, gain=6.0).check("power").cite == "47 CFR §15.247(b)(3)"


def test_psd_without_in_band_points_is_na() -> None:
    f = grid(2484, 2499, 50)
    c = run(f, rect(f, 2490, 2492, -60.0)).check("psd")
    assert c.passed is None and c.note == "Widen the span to cover 2400–2483.5 MHz."


# --- §15.215(c) containment (not on the page) -----------------------------------------------------
def _trapezoid(center_khz: int, flat_khz: int, f_lo: float, f_hi: float) -> tuple:
    """Flat top 0 dBm, 1 dB/kHz skirts on a 1 kHz grid: 20 dB points at ±(flat/2 + 20) kHz."""
    k = np.arange(round(f_lo * 1000), round(f_hi * 1000) + 1)
    a = -np.minimum(np.maximum(np.abs(k - center_khz) - flat_khz // 2, 0), 60).astype(float)
    return k / 1000, a


def test_containment_boundary_at_2400() -> None:
    f, a = _trapezoid(2410_000, 19_960, 2399.0, 2421.0)  # M1 = 2410 − 9.98 − 0.02 = 2400.000
    c = run(f, a).check("bw_containment")
    assert c.detail["m1MHz"] == 2400.0 and c.passed is True and c.margin == 0
    f, a = _trapezoid(2409_999, 19_960, 2399.0, 2421.0)  # 1 kHz lower
    c = run(f, a).check("bw_containment")
    assert c.passed is False and c.margin == pytest.approx(-1.0, abs=1e-6)
    assert c.review is True and c.cite == "47 CFR §15.215(c)"


def test_containment_boundary_at_2483p5() -> None:
    f, a = _trapezoid(2473_500, 19_960, 2462.0, 2484.5)  # M2 = 2483.500
    assert run(f, a).check("bw_containment").passed is True
    f, a = _trapezoid(2473_501, 19_960, 2462.0, 2484.5)
    assert run(f, a).check("bw_containment").passed is False


def test_containment_na_when_20db_points_off_span() -> None:
    f = grid(2430, 2440, 10)
    c = run(f, np.full(len(f), -10.0)).check("bw_containment")
    assert c.passed is None and c.value is None


# --- CSV round trip of an injected trace ----------------------------------------------------------
def test_csv_round_trip_of_injected_trace() -> None:
    case = next(
        c for c in g.load("wifi24", "wifi24.json")["cases"] if c["id"] == "be-low-20dbc-at-limit"
    )
    t = g.trace(g.load("wifi24", "traces.json"), case["trace"]["spec"], 100e3)
    back = parse_trace(g.to_csv(t.f, t.a))
    assert np.array_equal(back.f, t.f) and np.array_equal(back.a, t.a)
    cfg = Wifi24Config(antenna_gain_dbi=2)
    r1 = evaluate(t, cfg)
    r2 = evaluate(Trace(f=back.f, a=back.a, rbw=100e3), cfg)
    assert r1 == r2
    assert r1.check("band_edge_low").value == 20 and not math.isnan(r1.check("psd").value)
