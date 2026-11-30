"""Hand-written CBRS tests: containment, coverage guard, class differences, CSV round trip."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from rfcomp.core.trace import Trace, parse_trace
from rfcomp.techs.cbrs import CbrsConfig, evaluate, mask_required_span

GOLDEN = Path(__file__).parent / "golden" / "cbrs"
TRACES = json.loads((GOLDEN / "traces.json").read_text(encoding="utf-8"))
RBW = 30e3


def flat_trace(
    lo: float,
    hi: float,
    start: float,
    stop: float,
    level: float = 10.0,
    spurs: tuple[tuple[float, float, float], ...] = (),
) -> Trace:
    """Flat level 0.5 MHz inside the channel, −150 dBm floor, optional (f0, f1, level) spurs."""
    k = np.arange(round(start * 1000), round(stop * 1000) + 1, 10)
    a = np.full(len(k), -150.0)
    a[(k >= round((lo + 0.5) * 1000)) & (k <= round((hi - 0.5) * 1000))] = level
    for s0, s1, lv in spurs:
        a[(k >= round(s0 * 1000)) & (k <= round(s1 * 1000))] = lv
    return Trace(f=k / 1000.0, a=a, rbw=RBW)


def cfg(cls: str = "catA", bw: float = 20, **kw) -> CbrsConfig:
    kw.setdefault("antenna_gain_dbi", 0.0)
    if "center_mhz" not in kw:
        kw.setdefault("low_mhz", 3615.0)
    return CbrsConfig(device_class=cls, bw_mhz=bw, **kw)


def chk(result, key):
    return next(c for c in result.checks if c.detail["key"] == key)


# --- channel containment ------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("kw", "bw", "passed", "clear"),
    [
        ({"low_mhz": 3550.0}, 20, True, 0.0),
        ({"low_mhz": 3545.0}, 10, False, -5.0),
        ({"center_mhz": 3695.0}, 10, True, 0.0),  # 3690–3700
        ({"center_mhz": 3696.0}, 10, False, -1.0),  # 3691–3701
        ({"center_mhz": 3625.0}, 20, True, 65.0),
    ],
)
def test_channel_containment(kw: dict, bw: float, passed: bool, clear: float) -> None:
    c = cfg(bw=bw, **kw)
    lo, hi = c.edges()
    r = evaluate(flat_trace(lo, hi, lo - 40, hi + 40), c)
    ch = chk(r, "channel")
    assert ch.passed is passed and ch.margin == pytest.approx(clear)
    assert ch.cite == "47 CFR Part 96"


def test_config_needs_exactly_one_position_and_a_listed_bandwidth() -> None:
    with pytest.raises(ValueError, match="exactly one"):
        CbrsConfig(device_class="eud", bw_mhz=10, antenna_gain_dbi=0)
    with pytest.raises(ValueError, match="exactly one"):
        CbrsConfig(device_class="eud", bw_mhz=10, antenna_gain_dbi=0, low_mhz=3600, center_mhz=3605)
    with pytest.raises(ValueError, match="not one of"):
        evaluate(flat_trace(3600, 3612, 3560, 3650), cfg(bw=12, low_mhz=3600))


# --- coverage guard -----------------------------------------------------------------------------
def test_required_span_is_the_outermost_step_plus_one_window() -> None:
    assert mask_required_span(3615, 3635, 20, cbsd=True) == (3529, 3721)
    assert mask_required_span(3550, 3570, 20, cbsd=False) == (3529, 3721)


def test_short_span_is_na_with_the_span_to_widen_to() -> None:
    r = evaluate(flat_trace(3550, 3570, 3545, 3575), cfg(low_mhz=3550.0))
    m = chk(r, "mask")
    assert m.passed is None and m.na
    assert "Widen the span to 3529.000–3721.000 MHz (trace 3545.000–3575.000 MHz)" in m.note
    assert r.verdict == "FAIL"  # Cat A at +10 dBm/RBW is far over the EIRP limit; mask is N/A only


def test_full_span_clean_trace_passes_the_mask() -> None:
    r = evaluate(flat_trace(3615, 3635, 3525, 3725, level=-20), cfg())
    m = chk(r, "mask")
    assert m.detail["covered"] is True and m.passed is True and m.margin > 0


def test_failure_in_the_judged_part_fails_even_when_coverage_is_short() -> None:
    spur = ((3647.0, 3649.0, -30.0),)  # −30 dBm/RBW ≈ −14.8 dBm/MHz, 12–14 MHz out (limit −25)
    r = evaluate(flat_trace(3615, 3635, 3600, 3650, level=-20, spurs=spur), cfg())
    m = chk(r, "mask")
    assert m.passed is False and "Widen the span" in m.note


def test_partial_windows_are_never_judged() -> None:
    # spur in the last 0.2 MHz: a full 1 MHz window holds it at ≈ −41 dBm (passes −40); the page's
    # partial windows at the trace end are scaled up ~2 dB and fail. rfcomp judges full windows.
    t = flat_trace(3615, 3635, 3525, 3725, level=-20, spurs=((3724.8, 3725.0, -49.5),))
    m = chk(evaluate(t, cfg()), "mask")
    assert m.detail["legacy"]["margin"] < 0  # the page would fail on the extrapolated window
    assert m.passed is True and m.margin > 0


def test_aclr_na_when_adjacent_channels_not_covered() -> None:
    r = evaluate(flat_trace(3615, 3635, 3605, 3645, level=-20), cfg("eud"))
    a = chk(r, "aclr")
    assert a.passed is None and a.na and "both adjacent channels" in a.note


# --- the same trace as EUD and as Category A ----------------------------------------------------
def test_same_trace_eud_vs_cat_a() -> None:
    # emission 14–16 MHz above a 20 MHz channel at −20 dBm/MHz:
    # EUD near zone is B = 20 MHz (−13 dBm/MHz) → passes; a CBSD is beyond 10 MHz (−25) → fails
    lvl = -20 - 10 * np.log10(1e6 / RBW)
    t = flat_trace(3615, 3635, 3525, 3725, level=-20, spurs=((3649.0, 3651.0, lvl),))
    eud, cat_a = evaluate(t, cfg("eud")), evaluate(t, cfg("catA"))
    assert chk(eud, "mask").passed is True
    assert chk(cat_a, "mask").passed is False
    assert chk(cat_a, "mask").detail["segment"] == "-25 dBm/MHz beyond 10 MHz above the channel"
    assert chk(eud, "psd1").passed is None and chk(cat_a, "psd1").passed is True
    assert chk(eud, "aclr").passed is not None and chk(cat_a, "aclr").passed is None
    assert chk(eud, "eirp10").limit == 23 and chk(cat_a, "eirp10").limit == 30


def test_papr_na_without_input_for_cbsd_and_info_for_eud() -> None:
    t = flat_trace(3615, 3635, 3525, 3725, level=-20)
    p = chk(evaluate(t, cfg("catA")), "papr")
    assert p.passed is None and "pass --papr" in p.note
    assert chk(evaluate(t, cfg("catA", papr_db=13.0)), "papr").passed is True
    assert chk(evaluate(t, cfg("catA", papr_db=13.01)), "papr").passed is False
    assert chk(evaluate(t, cfg("eud", papr_db=20.0)), "papr").passed is None
    assert all(c.detail["key"] != "papr" for c in evaluate(t, cfg("eud")).checks)


def test_total_eirp_is_info_with_the_scaled_reference() -> None:
    t = flat_trace(3615, 3635, 3525, 3725, level=-20)
    te = chk(evaluate(t, cfg("eud")), "total_eirp")
    assert te.passed is None and te.detail["referenceDbm"] == pytest.approx(23 + 10 * np.log10(2))
    assert "26.01 dBm" in te.note


# --- CSV round trip of the injected golden traces -----------------------------------------------
INJECTED = [k for k, t in TRACES.items() if t["kind"] == "piecewise"]


@pytest.mark.parametrize("key", INJECTED, ids=[k[:12] for k in INJECTED])
def test_injected_trace_csv_round_trip(key: str, tmp_path: Path) -> None:
    spec = TRACES[key]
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
    back = parse_trace(p.read_text())
    assert np.array_equal(back.f, f) and np.array_equal(back.a, a)
    lo = (spec["segments"][0]["fromK"] - 500) / 1000  # in-band segment starts 0.5 MHz inside
    c = cfg("catA", 20, low_mhz=lo) if spec["stopK"] - spec["startK"] > 50_000 else cfg(low_mhz=lo)
    r1 = evaluate(Trace(f=f, a=a, rbw=RBW), c)
    r2 = evaluate(Trace(f=back.f, a=back.a, rbw=RBW), c)
    assert r1.model_dump() == r2.model_dump()
