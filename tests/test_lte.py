"""Hand-written LTE tests: containment, device classes, ERP/EIRP, public safety, coverage guard,
PAPR input, near-edge window floor, CSV round trip of the injected golden traces."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

from rfcomp.core.measure import channel_power
from rfcomp.core.trace import Trace, parse_rbw_hz, parse_trace
from rfcomp.techs.lte import LteConfig, evaluate, extra_required_span, mask_required_span

GOLDEN = Path(__file__).parent / "golden" / "lte"
TRACES = json.loads((GOLDEN / "traces.json").read_text(encoding="utf-8"))
CASES = json.loads((GOLDEN / "lte_mask.json").read_text(encoding="utf-8"))["cases"]
RBW = 30e3
PS_WINDOW_DB = 10 * math.log10(6250 / RBW)  # one 10 kHz point in a 6.25 kHz window, dBm/30 kHz


def flat_trace(
    lo: float,
    hi: float,
    start: float,
    stop: float,
    level: float = -20.0,
    spurs: tuple[tuple[float, float, float], ...] = (),
    inset: float = 0.5,
) -> Trace:
    """Flat level `inset` MHz inside the channel, −150 dBm floor, optional (f0, f1, level) spurs."""
    k = np.arange(round(start * 1000), round(stop * 1000) + 1, 10)
    a = np.full(len(k), -150.0)
    a[(k >= round((lo + inset) * 1000)) & (k <= round((hi - inset) * 1000))] = level
    for s0, s1, lv in spurs:
        a[(k >= round(s0 * 1000)) & (k <= round(s1 * 1000))] = lv
    return Trace(f=k / 1000.0, a=a, rbw=RBW)


def cfg(band: str = "B66", bw: float = 20, cls: str = "portable", **kw) -> LteConfig:
    kw.setdefault("antenna_gain_dbi", 0.0)
    return LteConfig(band=band, bw_mhz=bw, device_class=cls, **kw)


def chk(result, key):
    return next(c for c in result.checks if c.detail["key"] == key)


def run(c: LteConfig, pad: float = 10, **kw):
    lo, hi = c.edges()
    return evaluate(flat_trace(lo, hi, lo - pad, hi + pad, **kw), c)


# --- configuration ------------------------------------------------------------------------------
def test_config_validation() -> None:
    with pytest.raises(ValueError, match="exactly one"):
        LteConfig(band="B66", bw_mhz=20, device_class="mobile", antenna_gain_dbi=0)
    with pytest.raises(ValueError, match="band 'B7'"):
        run(cfg("B7", low_mhz=2500))
    with pytest.raises(ValueError, match="device class 'handheld'"):
        run(cfg(cls="handheld", low_mhz=1730))
    with pytest.raises(ValueError, match="not one of"):
        run(cfg("B13", bw=20, low_mhz=777))  # Band 13 has 5 and 10 MHz only


# --- channel containment ------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("band", "bw", "kw", "passed", "clear"),
    [
        ("B66", 20, {"low_mhz": 1710.0}, True, 0.0),
        ("B66", 10, {"center_mhz": 1775.0}, True, 0.0),  # 1770–1780
        ("B66", 10, {"center_mhz": 1775.001}, False, -0.001),  # 1 kHz past 1780
        ("B4", 20, {"low_mhz": 1740.0}, False, -5.0),  # 1740–1760: B4 ends at 1755
        ("B2", 10, {"low_mhz": 1845.0}, False, -5.0),
        ("B13", 10, {"center_mhz": 782.0}, True, 0.0),  # the only 10 MHz Band 13 channel
    ],
)
def test_channel_containment(band: str, bw: float, kw: dict, passed: bool, clear: float) -> None:
    ch = chk(run(cfg(band, bw, **kw)), "channel")
    assert ch.passed is passed and ch.margin == pytest.approx(clear, abs=1e-9)


# --- ERP vs EIRP --------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("band", "low", "kind"),
    [("B2", 1870, "EIRP"), ("B4", 1730, "EIRP"), ("B5", 830, "ERP"), ("B71", 670, "ERP")],
)
def test_power_is_erp_or_eirp_as_the_band_states(band: str, low: float, kind: str) -> None:
    c = cfg(band, 10, low_mhz=low, antenna_gain_dbi=3.0)
    p = chk(run(c), "power")
    eirp = p.detail["conductedDbm"] + 3.0
    assert p.label == kind
    assert p.value == pytest.approx(eirp - 2.15 if kind == "ERP" else eirp, abs=1e-12)


# --- device classes -----------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("band", "bw", "low", "cls", "limit", "cite", "review"),
    [
        ("B12", 10, 702, "portable", 34.77, "§27.50(c)(10)", False),
        ("B12", 10, 702, "mobile", 44.77, "§27.50(c)(9)", True),
        ("B13", 10, 777, "portable", 34.77, "§27.50(b)(10)", False),
        ("B13", 10, 777, "mobile", 44.77, "§27.50(b)(9)", True),
        ("B71", 20, 670, "fixed", 34.77, "§27.50(c)(10)", False),
        ("B5", 10, 830, "mobile", 38.45, "§22.913(a)(5)", False),
        ("B2", 20, 1870, "mobile", 33, "§24.232(c)", False),
        ("B4", 20, 1730, "fixed", 30, "§27.50(d)(4)", False),
        ("B66", 10, 1745, "fixed", 30, "§27.50(d)(4)", False),  # 1745–1755: inside 1710–1755
    ],
)
def test_power_limit_by_class_boundary_pair(
    band: str, bw: float, low: float, cls: str, limit: float, cite: str, review: bool
) -> None:
    c0 = cfg(band, bw, cls, low_mhz=low)
    lo, hi = c0.edges()
    t = flat_trace(lo, hi, lo - 10, hi + 10)
    pw = channel_power(t.f, t.a, RBW, lo, hi)
    erp = 2.15 if chk(evaluate(t, c0), "power").label == "ERP" else 0.0
    at = limit + erp - pw - 1e-9  # gain that puts the radiated power on the limit (pass side)
    p_at = chk(evaluate(t, cfg(band, bw, cls, low_mhz=low, antenna_gain_dbi=at)), "power")
    p_over = chk(evaluate(t, cfg(band, bw, cls, low_mhz=low, antenna_gain_dbi=at + 0.01)), "power")
    assert p_at.limit == limit and p_at.passed is True and p_at.margin == pytest.approx(0, abs=1e-8)
    assert p_over.passed is False and p_over.margin == pytest.approx(-0.01, abs=1e-8)
    assert cite in p_at.cite and p_at.review is review


@pytest.mark.parametrize(
    ("band", "bw", "low", "words"),
    [
        ("B2", 20, 1870, "§24.232(c)"),
        ("B5", 10, 830, "§22.913(a)(5)"),
        ("B12", 10, 702, "fixed and base station"),
        ("B13", 10, 777, "fixed and base station"),
        ("B66", 10, 1745.001, "1755–1780"),  # 1 kHz above 1755: fixed is no longer covered
        ("B66", 20, 1760, "1755–1780"),
    ],
)
def test_fixed_power_na_where_the_rule_sets_no_uplink_limit(
    band: str, bw: float, low: float, words: str
) -> None:
    r = run(cfg(band, bw, "fixed", low_mhz=low, antenna_gain_dbi=30.0))  # far over any 3 W limit
    p = chk(r, "power")
    assert p.passed is None and p.na and p.limit is None and p.review is True
    assert p.note.startswith("Not evaluated (fixed):") and words in p.note
    assert chk(r, "mask").passed is True  # the masks are still judged


# --- Band 13 public safety ----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("cls", "limit", "cite"),
    [
        ("portable", -35, "§27.53(c)(4)"),
        ("mobile", -35, "§27.53(c)(4)"),
        ("fixed", -46, "§27.53(c)(3)"),
    ],
)
@pytest.mark.parametrize("spur_at", [770.0, 798.0])
def test_public_safety_boundary_pair(cls: str, limit: float, cite: str, spur_at: float) -> None:
    c = cfg("B13", 10, cls, center_mhz=782.0)
    level = limit - PS_WINDOW_DB  # dBm/30 kHz at one point → limit in 6.25 kHz
    results = {}
    for name, lv in (("at", level - 1e-9), ("over", level + 0.01)):
        t = flat_trace(777, 787, 760, 810, spurs=((spur_at, spur_at, lv),))
        results[name] = evaluate(t, c)
    ps_at, ps_over = chk(results["at"], "mask_ps"), chk(results["over"], "mask_ps")
    assert ps_at.detail["covered"] is True and ps_at.limit == limit
    assert ps_at.passed is True and ps_at.margin == pytest.approx(0, abs=1e-8)
    assert ps_over.passed is False and ps_over.margin == pytest.approx(-0.01, abs=1e-8)
    assert ps_at.detail["atMHz"] == spur_at and cite in ps_at.cite
    assert ps_at.review is (cls == "fixed")
    for r in results.values():  # the −13 dBm mask is judged at the same point and passes
        assert chk(r, "mask").passed is True


def test_minus_13_mask_also_applies_inside_public_safety_ranges() -> None:
    # A broad −20 dBm/100 kHz emission across 770–771 MHz fails −35 dBm/6.25 kHz and passes
    # −13 dBm/100 kHz: two verdicts, not one.
    lv = -20 - 10 * math.log10(1e5 / RBW)
    t = flat_trace(777, 787, 760, 810, spurs=((770.0, 771.0, lv),))
    r = evaluate(t, cfg("B13", 10, center_mhz=782.0))
    assert chk(r, "mask").passed is True and chk(r, "mask_ps").passed is False
    assert r.verdict == "FAIL"


def test_public_safety_na_until_763_to_805_is_covered() -> None:
    assert extra_required_span(
        [{"loMHz": 763, "hiMHz": 775, "bwHz": 6250}, {"loMHz": 793, "hiMHz": 805, "bwHz": 6250}]
    ) == pytest.approx((762.99375, 805.00625))
    r = run(cfg("B13", 10, center_mhz=782.0), pad=5)
    ps = chk(r, "mask_ps")
    assert ps.passed is None and ps.na
    assert "Widen the span to 762.994–805.006 MHz (trace 772.000–792.000 MHz)" in ps.note
    assert chk(r, "mask").passed is True  # the −13 dBm mask needs only 776.8–787.2 MHz


def test_no_public_safety_check_outside_band_13() -> None:
    assert all(c.detail["key"] != "mask_ps" for c in run(cfg(low_mhz=1730)).checks)


# --- coverage guard -----------------------------------------------------------------------------
def test_required_span_is_one_window_past_the_near_edge_zone() -> None:
    assert mask_required_span(1730, 1750, 1.0, 1e6) == (1728, 1752)
    lo, hi = mask_required_span(702, 712, 0.1, 1e5)
    assert lo == pytest.approx(701.8) and hi == pytest.approx(712.2)


def test_short_span_is_na_with_the_span_to_widen_to() -> None:
    r = run(cfg(low_mhz=1730), pad=1.5)
    m = chk(r, "mask")
    assert m.passed is None and m.na
    assert "Widen the span to 1728.000–1752.000 MHz (trace 1728.500–1751.500 MHz)" in m.note


def test_failure_in_the_judged_part_fails_even_when_coverage_is_short() -> None:
    lv = -5 - 10 * math.log10(1e6 / RBW * 10e3 / RBW)  # ≈ −5 dBm in 1 MHz: over −13
    r = run(cfg(low_mhz=1730), pad=1.9, spurs=((1750.4, 1750.6, lv + 20),))
    m = chk(r, "mask")
    assert m.passed is False and "Widen the span" in m.note


def test_partial_windows_are_never_judged() -> None:
    # spur in the last 0.2 MHz: a full 1 MHz window holds it under −13 dBm; the page's partial
    # window at the trace end is scaled up 5× and fails. rfcomp judges full windows only.
    lv = -15 - 10 * math.log10(21 * 10e3 / RBW)  # 21 points ≈ −15 dBm in a full window
    t = flat_trace(1730, 1750, 1720, 1760, spurs=((1759.8, 1760.0, lv),))
    m = chk(evaluate(t, cfg(low_mhz=1730)), "mask")
    assert m.detail["legacy"]["margin"] < 0
    assert m.passed is True and m.margin > 0


# --- PAPR ---------------------------------------------------------------------------------------
def test_papr_is_an_input() -> None:
    r = run(cfg(low_mhz=1730))
    p = chk(r, "papr")
    assert p.passed is None and p.na and "pass --papr" in p.note
    assert "§27.50(d)(5)" in p.cite
    assert chk(run(cfg(low_mhz=1730, papr_db=13.0)), "papr").passed is True
    assert chk(run(cfg(low_mhz=1730, papr_db=13.01)), "papr").passed is False
    assert chk(run(cfg("B2", 20, low_mhz=1870, papr_db=13.01)), "papr").cite.endswith("§24.232(d)")
    b5 = chk(run(cfg("B5", 10, low_mhz=830, papr_db=20.0)), "papr")
    assert b5.passed is None and not b5.na and "no PAPR limit" in b5.cite
    assert all(c.detail["key"] != "papr" for c in run(cfg("B5", 10, low_mhz=830)).checks)


# --- near-edge window ---------------------------------------------------------------------------
def test_near_edge_window_floor_is_flagged_for_review() -> None:
    # a 40 kHz-wide signal: 1 % of its 26 dB EBW is under 1 kHz, so the legacy 1 kHz floor applies
    c = cfg("B2", 1.4, low_mhz=1870)
    m = chk(run(c, inset=0.68), "mask")
    assert m.detail["nearWindowHz"] == 1000 and m.review is True
    m = chk(run(c), "mask")  # 0.4 MHz signal: 1 % of EBW ≈ 4 kHz, from the rule
    assert m.detail["nearWindowHz"] > 1000 and m.review is False


# --- CSV round trip of the injected golden traces -----------------------------------------------
INJECTED = {c["trace"]["sha256"]: c for c in CASES if c["mode"] == "injected"}


@pytest.mark.parametrize("key", list(INJECTED), ids=[INJECTED[k]["id"] for k in INJECTED])
def test_injected_trace_csv_round_trip(key: str, tmp_path: Path) -> None:
    spec, case = TRACES[key], INJECTED[key]
    ks = np.arange(spec["startK"], spec["stopK"] + 1, spec["stepK"])
    a = np.full(len(ks), float(spec["floor"]))
    for s in spec["segments"]:
        a[(ks >= s["fromK"]) & (ks <= s["toK"])] = s["level"]
    f = ks / 1000.0
    p = tmp_path / "trace.csv"
    p.write_text(
        "RBW,30000,Hz\n"
        + "".join(f"{float(x)!r},{float(y)!r}\n" for x, y in zip(f, a, strict=True))
    )
    text = p.read_text()
    parsed, rbw = parse_trace(text), parse_rbw_hz(text)
    assert np.array_equal(parsed.f, f) and np.array_equal(parsed.a, a) and rbw == RBW
    back = Trace(f=parsed.f, a=parsed.a, rbw=rbw)
    k = case["controls"]
    c = cfg(k["band"], float(k["bw"]), low_mhz=case["geometry"]["lo"], antenna_gain_dbi=2.0)
    r1 = evaluate(Trace(f=f, a=a, rbw=RBW), c)
    r2 = evaluate(back, c)
    assert r1.model_dump() == r2.model_dump()


# --- Band 13 GNSS, §27.53(f) (v0.5.1) -----------------------------------------------------------
GNSS_RBW = 10e3


def gnss_trace(
    start: float = 1555.0,
    stop: float = 1615.0,
    plateau: tuple[float, float, float] | None = None,
    spur: tuple[float, float] | None = None,
) -> Trace:
    """10 kHz grid at −150 dBm/10 kHz, an optional (f0, f1, level) plateau and (f, level) spur."""
    k = np.arange(round(start * 1000), round(stop * 1000) + 1, 10)
    a = np.full(len(k), -150.0)
    if plateau:
        a[(k >= round(plateau[0] * 1000)) & (k <= round(plateau[1] * 1000))] = plateau[2]
    if spur:
        a[k == round(spur[0] * 1000)] = spur[1]
    return Trace(f=k / 1000.0, a=a, rbw=GNSS_RBW)


def b13(**kw) -> LteConfig:
    kw.setdefault("gnss_antenna_gain_dbi", 0.0)
    return cfg("B13", bw=10, cls="portable", center_mhz=782.0, **kw)


def run_gnss(c: LteConfig, gt: Trace | None):
    return evaluate(flat_trace(777, 787, 767, 797), c, gnss_trace=gt)


def test_gnss_limits_from_yaml() -> None:
    from rfcomp.limits import load

    g = load().function("lteGnss")
    assert g["cite"] == "§27.53(f)" and g["bands"] == ["B13"]
    assert (g["loMHz"], g["hiMHz"]) == tuple(load().fcc["gnss"]["bands"]["L1"])
    assert (g["widebandDbwPerMHz"], g["discreteDbw"], g["discreteMaxBwHz"]) == (-70, -80, 700)


def test_gnss_only_band13() -> None:
    r = run(cfg(low_mhz=1720))
    assert not any(str(c.detail["key"]).startswith("gnss") for c in r.checks)
    with pytest.raises(ValueError, match="only for Band 13"):
        evaluate(flat_trace(1720, 1740, 1710, 1750), cfg(low_mhz=1720), gnss_trace=gnss_trace())


def test_gnss_na_when_main_trace_does_not_cover() -> None:
    r = run_gnss(b13(), None)
    for key in ("gnss_wideband", "gnss_discrete"):
        c = chk(r, key)
        assert c.na and c.passed is None and c.value is None
        assert "Widen the span" in (c.note or "") and c.cite == "47 CFR §27.53(f)"
        assert c.review
    assert r.verdict == "PASS"  # N/A never fails the run


def test_gnss_na_without_gnss_gain() -> None:
    r = run_gnss(b13(gnss_antenna_gain_dbi=None), gnss_trace())
    assert all(chk(r, k).na for k in ("gnss_wideband", "gnss_discrete"))
    assert "--gnss-antenna-gain" in (chk(r, "gnss_wideband").note or "")


@pytest.mark.parametrize(
    ("level", "passed", "margin"),
    [(-60.0 - 1e-9, True, 0.0), (-59.99, False, -0.01)],
)
def test_gnss_wideband_boundary(level: float, passed: bool, margin: float) -> None:
    # 101 points of 10 kHz in a 1 MHz window, scaled to 1 MHz: level + 20 dB per MHz; −60 → −40
    r = run_gnss(b13(), gnss_trace(plateau=(1570, 1580, level)))
    c = chk(r, "gnss_wideband")
    assert c.limit == -40.0 and c.unit == "dBm/MHz" and c.detail["covered"] is True
    assert c.value == pytest.approx(level + 20, abs=1e-9)
    assert c.passed is passed and c.margin == pytest.approx(margin, abs=1e-8)


@pytest.mark.parametrize(("spur", "passed"), [(-50.0, True), (-49.99, False)])
def test_gnss_discrete_boundary(spur: float, passed: bool) -> None:
    r = run_gnss(b13(), gnss_trace(spur=(1590.0, spur)))
    c = chk(r, "gnss_discrete")
    assert (c.value, c.limit, c.passed) == (spur, -50.0, passed)
    assert c.detail["atMHz"] == pytest.approx(1590.0)
    assert "wider than 700 Hz" in (c.note or "")  # 10 kHz RBW: conservative reading
    assert chk(r, "gnss_wideband").passed is True


def test_gnss_eirp_uses_gnss_gain() -> None:
    r = run_gnss(b13(gnss_antenna_gain_dbi=3.0), gnss_trace(spur=(1590.0, -53.0)))
    assert chk(r, "gnss_discrete").value == pytest.approx(-50.0)
    assert chk(r, "gnss_discrete").passed is True


def test_gnss_partial_coverage() -> None:
    # 1559–1610 exactly: discrete judged; wideband needs half a window past each end
    r = run_gnss(b13(), gnss_trace(1559, 1610))
    assert chk(r, "gnss_discrete").passed is True
    wb = chk(r, "gnss_wideband")
    assert wb.na and "1558.500–1610.500" in (wb.note or "")
    # a judged window over the limit fails even when coverage is partial
    r = run_gnss(b13(), gnss_trace(1559, 1610, plateau=(1580, 1590, -50.0)))
    assert chk(r, "gnss_wideband").passed is False


def test_gnss_main_trace_used_when_it_covers() -> None:
    c = b13()
    k = np.arange(760_000, 1_620_000 + 1, 10)
    a = np.full(len(k), -150.0)
    a[(k >= 777_500) & (k <= 786_500)] = -20.0
    a[k == 1_600_000] = -40.0
    r = evaluate(Trace(f=k / 1000.0, a=a, rbw=RBW), c)
    d = chk(r, "gnss_discrete")
    assert d.passed is False and d.detail["gnssTrace"] == "main"
