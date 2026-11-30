"""Hand-computed tests for rfcomp.coloc: radio lists and each intentional difference from the
legacy co-location pages (docs/MIGRATION_PLAN.md)."""

from __future__ import annotations

import math

import pytest

from rfcomp.coloc import im, mpe, plan, radiolist
from rfcomp.coloc.radios import Radio
from rfcomp.core.units import dbm_to_mw
from rfcomp.limits import load as load_limits
from rfcomp.reports.console import status


def R(tech: str, fc: float = 0, bw: float = 0, **kw: object) -> Radio:
    from rfcomp.coloc.radios import techs

    t = techs()[tech]
    base = {"tech": tech, "on": t.tx is not None, "fc": fc or t.fc, "bw": bw or t.bw}
    return Radio(**{**base, **kw})


def checks(result, key: str):  # type: ignore[no-untyped-def]
    return [c for c in result.checks if c.detail.get("key") == key]


# ------------------------------------------------------------------------------- radio lists
CSV = """# comment
tech,band,freq_mhz,bw_mhz,pwr_dbm,gain_dbi,duty_pct,separation_cm
halow,,915,1,24,2,100,20
lte,b13,782,10,23,2,50,20
gnss,L1,,,,,,20
"""


def test_csv_list_parses() -> None:
    rl = radiolist.parse_text(CSV, "x.csv", "csv")
    assert [r.preset for r in rl.rows] == ["halow", "lteB13", "gnss"]
    assert rl.separation_cm == 20 and rl.use is None
    assert [r.tx for r in rl.rows] == [True, True, False]
    radios = rl.radios()
    assert radios[1].duty == 50 and radios[2].rxBands == ["L1"]  # type: ignore[attr-defined]


def test_yaml_list_parses_top_level_values() -> None:
    text = (
        "use: portable\nseparation_cm: 5\nmains: no\n"
        "radios:\n  - {tech: wifi24, freq_mhz: 2437, bw_mhz: 20}\n"
    )
    rl = radiolist.parse_text(text, "x.yaml", "yaml")
    assert rl.use == "portable" and rl.separation_cm == 5 and rl.mains is False


@pytest.mark.parametrize(
    "row, msg",
    [
        ("wifi9,,2437,20,", "tech must be one of"),
        ("lte,,782,10,", "lte needs band"),
        ("lte,B99,782,10,", "band must be one of"),
        ("halow,B13,915,1,", "band applies only"),
        ("halow,,915,3,", "bw_mhz for Wi-Fi HaLow must be one of"),
        ("halow,,915,,", "give freq_mhz and bw_mhz"),
        ("gnss,L1,1575.42,,", "GNSS is receive-only"),
        ("gnss,L2,,,", "GNSS band must be"),
        ("halow,,915,1,101", "duty_pct must be 0–100"),
        ("halow,,abc,1,", "freq_mhz must be a number"),
    ],
)
def test_bad_rows_are_rejected(row: str, msg: str) -> None:
    with pytest.raises(radiolist.RadioListError, match=msg):
        radiolist.parse_text(f"tech,band,freq_mhz,bw_mhz,duty_pct\n{row}\n", "x.csv", "csv")


def test_unknown_column_and_disagreeing_separation_rejected() -> None:
    with pytest.raises(radiolist.RadioListError, match="unknown column"):
        radiolist.parse_text("tech,freq\nhalow,915\n", "x.csv", "csv")
    with pytest.raises(radiolist.RadioListError, match="separation_cm differs"):
        radiolist.parse_text(
            "tech,freq_mhz,bw_mhz,separation_cm\nhalow,915,1,20\nwifi24,2437,20,5\n", "x.csv", "csv"
        )


def test_required_inputs_are_never_defaulted() -> None:
    rl = radiolist.parse_text("tech,band,freq_mhz,bw_mhz\nlte,B13,782,10\n", "x.csv", "csv")
    radiolist.require(rl, "im")  # im needs no power, gain or duty
    with pytest.raises(radiolist.RadioListError, match="pwr_dbm") as e:
        radiolist.require(rl, "mpe")
    assert "gain_dbi" in str(e.value)
    with pytest.raises(radiolist.RadioListError) as e:
        radiolist.require(rl, "plan")
    for k in ("impl", "device_class (mobile | portable | fixed)"):
        assert k in str(e.value)
    rl = radiolist.parse_text(
        "tech,freq_mhz,bw_mhz,pwr_dbm,gain_dbi,impl\nhalow,915,1,24,2,module\n", "x.csv", "csv"
    )
    with pytest.raises(radiolist.RadioListError) as e:
        radiolist.require(rl, "plan")
    for k in ("grant_gain_dbi", "same_antenna_type", "grant_exposure"):
        assert k in str(e.value)


# --------------------------------------------------------------------------- containment
@pytest.mark.parametrize(
    "tech, fc, bw, passed, clear",
    [
        ("halow", 902.5, 1, True, 0.0),  # lower edge on 902 MHz: inside
        ("halow", 902.499, 1, False, -0.001),  # 1 kHz below
        ("halow", 927.5, 1, True, 0.0),
        ("halow", 927.501, 1, False, -0.001),
        ("wifi5", 5340, 20, True, 0.0),  # 5330–5350: top of U-NII-2A
        ("wifi5", 5400, 20, False, -60.0),  # 5390–5410: in the 5350–5470 gap
        ("wifi5", 5480, 20, True, 0.0),  # 5470–5490: bottom of U-NII-2C
        ("lteB13", 782, 10, True, 0.0),
        ("cbrs", 3545, 10, False, -10.0),
    ],
)
def test_channel_containment(tech: str, fc: float, bw: float, passed: bool, clear: float) -> None:
    run = im.evaluate([R(tech, fc, bw)], im.ImConfig(10))
    (c,) = checks(run.result, "channel")
    assert c.passed is passed
    assert c.margin == pytest.approx(clear, abs=1e-9)


def test_whole_band_radios_have_no_containment_check() -> None:
    run = im.evaluate([R("halow", whole=True)], im.ImConfig(10))
    assert checks(run.result, "channel") == []


# -------------------------------------------------------------------------------------- im
def test_licensed_only_product_is_info_mixed_product_is_judged() -> None:
    # LTE B13 alone: 2·f = 1554–1574 MHz, inside restricted 1435–1626.5 (page: "FCC: restricted")
    run = im.evaluate([R("lteB13", 782, 10)], im.ImConfig(2))
    (c,) = checks(run.result, "im_restricted_licensed")
    assert status(c) == "INFO" and "§15.205 applies to Part 15" in (c.note or "")
    assert run.result.passed
    # HaLow + B13: f(HaLow) − f(B13) = 127.5–138.5 MHz, in 123–138 → MEASURE (not a FAIL)
    run = im.evaluate([R("halow", 915, 1), R("lteB13", 782, 10)], im.ImConfig(2))
    c = next(
        x
        for x in checks(run.result, "im_restricted")
        if x.detail["label"].startswith("f(Wi-Fi HaLow) −")
    )
    assert status(c) == "MEASURE" and c.passed is None and c.value == pytest.approx(-10.5)
    assert (c.note or "").startswith(
        "Verify ≤ §15.209 level (radiated, 3 m) in 123–138 MHz (43.5 dBµV/m quasi-peak (150 µV/m))."
    )
    assert "54 dBµV/m" not in (c.note or "")  # the page's action quotes the >960 MHz level
    assert run.result.passed


def test_restricted_boundary_touching_measures_one_khz_clear_passes() -> None:
    # f(HaLow) + f(Wi-Fi) high edge = 912 + 2420 = 3332 = lower edge of restricted 3332–3339
    def product(halow_fc: float):  # type: ignore[no-untyped-def]
        run = im.evaluate([R("halow", halow_fc, 1), R("wifi24", 2410, 20)], im.ImConfig(2))
        return next(
            c
            for c in checks(run.result, "im_restricted")
            if c.detail["label"] == "f(Wi-Fi HaLow) + f(Wi-Fi 2.4 GHz)"
        )

    touch, clear = product(911.5), product(911.499)
    assert status(touch) == "MEASURE" and touch.value == 0.0
    assert clear.passed is True and clear.margin == pytest.approx(0.001, abs=1e-9)


def test_gnss_band_selection() -> None:
    # 2·f(HaLow) − f(B71) ≈ 1167–1173 MHz lands on GNSS L5 (1164–1215 MHz);
    # an L1-only receiver ignores it
    radios = [R("halow", 925, 1), R("lteB71", 680.5, 5)]
    both = im.evaluate([*radios, R("gnss")], im.ImConfig(10))
    l1 = im.evaluate([*radios, R("gnss", rxBands=["L1"])], im.ImConfig(10))
    names = lambda run: {b.n for p in run.products for b in p.rx}  # noqa: E731
    assert "GNSS L5" in names(both) and "GNSS L5" not in names(l1)


def test_action_text_numbers_come_from_limits() -> None:
    p = next(
        p
        for p in im.products([R("halow", 915, 1), R("wifi24", 2437, 20)])
        if p.sev == 2 and len(p.srcs) == 2
    )
    g = load_limits().fcc["generalLimits15209"]
    lim = g["above960MHz"]
    want = f"({lim['avgDbuvPerM']} dBµV/m avg, {lim['peakDbuvPerM']} peak at {g['distanceM']} m)"
    assert want in im.action(p)


def test_harmonics_range() -> None:
    with pytest.raises(ValueError, match="2–10"):
        im.evaluate([R("halow", 915, 1)], im.ImConfig(11))


# ------------------------------------------------------------------------------------- mpe
def test_mpe_hand_computed_ratio() -> None:
    # HaLow 24 dBm + 2 dBi at 20 cm: S = 398.1 mW / (4π·400) = 0.07921 mW/cm²; MPE(914.5) = 0.6097
    run = mpe.evaluate([R("halow", 915, 1, pwr=24, gain=2, duty=100)], mpe.MpeConfig("mobile", 20))
    (c,) = checks(run.result, "exposure")
    s = dbm_to_mw(26) / (4 * math.pi * 400)
    assert c.value == pytest.approx(s / (914.5 / 1500), rel=1e-12)
    assert c.passed is True and c.unit == "ratio"


def test_mpe_missing_duty_is_na() -> None:
    run = mpe.evaluate(
        [
            R("halow", 915, 1, pwr=24, gain=2, duty=None),
            R("wifi24", 2437, 20, pwr=20, gain=3, duty=100),
        ],
        mpe.MpeConfig("mobile", 20),
    )
    rows = checks(run.result, "exposure")
    assert [status(c) for c in rows] == ["N/A"]
    (s,) = checks(run.result, "exposure_sum")
    assert status(s) == "N/A" and "Wi-Fi HaLow" in (s.note or "")
    assert run.result.passed  # N/A never counts as a pass or a fail


def test_mpe_separation_below_formula_range_is_rejected() -> None:
    # the page clamps 0.4 cm to 0.5 cm and turns 0 into 20 cm
    for d in (0.4, 0.0):
        with pytest.raises(ValueError, match="at least 0.5 cm"):
            mpe.evaluate(
                [R("halow", 915, 1, pwr=24, gain=2, duty=100)], mpe.MpeConfig("portable", d)
            )


def test_mpe_outside_pth_range_fails_without_a_value() -> None:
    run = mpe.evaluate(
        [R("halow", 915, 1, pwr=24, gain=2, duty=100)], mpe.MpeConfig("portable", 40.01)
    )
    (c,) = checks(run.result, "exposure")
    assert c.passed is False and c.value is None and "0.3–6 GHz at 0.5–40 cm" in (c.note or "")
    (s,) = checks(run.result, "exposure_sum")
    assert s.passed is False and s.value is None


def test_mpe_per_radio_ratio_is_its_own_check() -> None:
    # Wi-Fi alone over its limit at 3 cm; HaLow small: the radio check and the sum both fail
    run = mpe.evaluate(
        [
            R("wifi24", 2437, 20, pwr=20, gain=3, duty=100),
            R("halow", 915, 1, pwr=0, gain=0, duty=1),
        ],
        mpe.MpeConfig("mobile", 3),
    )
    rows = checks(run.result, "exposure")
    assert [c.passed for c in rows] == [False, True]


# ------------------------------------------------------------------------------------ plan
def module(tech: str, fc: float, bw: float, **kw: object) -> Radio:
    base = dict(
        pwr=23,
        gain=2,
        duty=100,
        impl="module",
        fccId="X",
        grantGain=3,
        sameType=True,
        grantExp="mobile",
    )
    return R(tech, fc, bw, **{**base, **kw})


CFG = plan.PlanConfig(use="mobile", separation_cm=20, antenna_spacing_cm=5, mains=False)


def test_plan_splits_path_reasons_into_checks() -> None:
    r = module("halow", 915, 1, gain=3.01, sameType=False)
    run = plan.evaluate(
        [r], plan.PlanConfig(use="portable", separation_cm=20, antenna_spacing_cm=5, mains=False)
    )
    by = {c.detail["key"]: c for c in run.result.checks if c.detail.get("radio") == 0}
    assert by["grant_gain"].passed is False and by["grant_gain"].margin == pytest.approx(-0.01)
    assert by["grant_antenna_type"].passed is False
    assert by["grant_exposure"].passed is False
    assert run.plan.paths[0].kind == "chg" and len(run.plan.paths[0].why) == 3


@pytest.mark.parametrize(
    "dc, limit, passed",
    [("portable", 34.77, False), ("mobile", 44.77, True), ("fixed", None, None)],
)
def test_plan_lte_power_uses_device_class(
    dc: str, limit: float | None, passed: bool | None
) -> None:
    # B13: 35 dBm + 2 dBi − 2.15 = 34.85 dBm ERP
    run = plan.evaluate([module("lteB13", 782, 10, pwr=35, deviceClass=dc)], CFG)
    (c,) = checks(run.result, "radiated_power")
    assert c.value == pytest.approx(34.85)
    assert c.limit == limit and c.passed is passed
    if dc == "fixed":
        assert status(c) == "N/A" and "site data" in (c.note or "")


def test_plan_cbrs_power_uses_class() -> None:
    # Category A: 30 dBm/10 MHz → 33.01 dBm for 20 MHz; the page always uses the EUD 23 dBm
    run = plan.evaluate([module("cbrs", 3625, 20, pwr=28, gain=5, deviceClass="catA")], CFG)
    (c,) = checks(run.result, "radiated_power")
    assert c.limit == pytest.approx(30 + 10 * math.log10(2)) and c.passed is True


def test_plan_own_design_power_still_judged() -> None:
    run = plan.evaluate(
        [module("lteB13", 782, 10, pwr=40, impl="own", deviceClass="portable")], CFG
    )
    assert run.plan.paths[0].kind == "full"
    (c,) = checks(run.result, "radiated_power")
    assert c.passed is False  # the page's own-design path never checks power
    assert checks(run.result, "grant_gain") == []


def test_plan_colocation_spacing_from_limits() -> None:
    lim = load_limits().colocation.colocatedSpacingCm
    two = [module("halow", 915, 1), module("wifi24", 2437, 20)]
    at = plan.build(two, plan.PlanConfig("mobile", 20, lim, False))
    below = plan.build(two, plan.PlanConfig("mobile", 20, lim - 0.01, False))
    assert at.coloc is False and below.coloc is True


def test_plan_skips_receive_only_radios() -> None:
    run = plan.evaluate([module("halow", 915, 1), R("gnss")], CFG)
    assert [p.n for p in run.plan.paths] == ["Wi-Fi HaLow"]


def test_plan_missing_duty_makes_exposure_na() -> None:
    run = plan.evaluate([module("halow", 915, 1, duty=None)], CFG)
    (s,) = checks(run.result, "exposure_sum")
    assert status(s) == "N/A"
    assert any(r.test == "RF exposure: not evaluated" for r in run.plan.rows)


# --------------------------------------------------------------------------------- MEASURE
@pytest.mark.parametrize(
    "band, text",
    [
        ((37.5, 38.25), "40.0 dBµV/m quasi-peak (100 µV/m)"),  # 20·log10(100)
        ((123, 138), "43.5 dBµV/m quasi-peak (150 µV/m)"),  # 20·log10(150) = 43.52
        ((608, 614), "46.0 dBµV/m quasi-peak (200 µV/m)"),  # 20·log10(200) = 46.02
        ((960, 1240), "54 dBµV/m (quasi-peak to 1 GHz, average above; 74 dBµV/m peak)"),
        ((1435, 1626.5), "54 dBµV/m average, 74 dBµV/m peak"),
    ],
)
def test_level_15209(band: tuple[float, float], text: str) -> None:
    assert im.level_15209(*band) == text


def test_im_measure_is_pass_only_channel_fails() -> None:
    from rfcomp.reports.console import overall

    radios = [R("halow", 915, 1), R("lteB13", 782, 10)]
    run = im.evaluate(radios, im.ImConfig(10))
    n = sum(1 for c in run.result.checks if c.measure)
    assert n > 0 and run.result.verdict == "PASS"
    assert overall(run.result) == f"Overall: PASS ({n} products to measure)"
    bad = im.evaluate([R("halow", 901, 1), radios[1]], im.ImConfig(10))
    assert bad.result.verdict == "FAIL"
    assert {c.detail["key"] for c in bad.result.checks if c.passed is False} == {"channel"}


def test_gnss_l1_hits() -> None:
    run = im.evaluate([R("lteB13", 782, 10), R("gnss")], im.ImConfig(2))
    assert [p.label for p in im.gnss_l1_hits(run.products)] == ["2·f(LTE B13 (Upper 700 C))"]


def test_plan_has_a_row_per_measure_product() -> None:
    radios = [module("halow", 915, 1), module("lteB13", 782, 10, deviceClass="mobile")]
    run = plan.evaluate(radios, CFG)
    measured = [
        c.detail["label"] for c in im.evaluate(radios, im.ImConfig(10)).result.checks if c.measure
    ]
    rows = [r for r in run.plan.rows if r.freq_mhz]
    assert [r.test.removeprefix("Radiated spurious, restricted band: ") for r in rows] == measured
    r = next(r for r in rows if r.test.endswith("f(Wi-Fi HaLow) − f(LTE B13 (Upper 700 C))"))
    assert r.freq_mhz == "127.5–138.5"
    assert (
        r.radios_on == "Wi-Fi HaLow on 915 MHz (1 MHz), LTE B13 (Upper 700 C) on 782 MHz (10 MHz)"
    )
    assert r.limit == "≤ 43.5 dBµV/m quasi-peak (150 µV/m) at 3 m"
    assert r.rule == "§15.205 / §15.209; ANSI C63.10; KDB 996369"
