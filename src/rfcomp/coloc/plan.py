"""Co-location test plan: certification path per radio and a lab test matrix.

Port of legacy tools/coloc-plan (status `review`): `paths` and `rows` reproduce the page's
certification paths and test matrix (text included), checked against tests/golden/coloc/. As on the
page, the plan covers every channel: products and exposure use each radio's whole band.

Intentional differences (docs/MIGRATION_PLAN.md):
  - each product `coloc im` marks MEASURE (Part 15 source in a §15.205 restricted band, on the
    configured channels) adds a radiated-spurious row with its frequency, the radios to switch on
    and the §15.209 level to verify;
  - the page's one path per radio merges several verdicts; rfcomp judges each as its own check
    (antenna gain vs grant, antenna type, use condition vs grant exposure, licensed radiated power,
    exposure sum). The path itself is reported (paths table, console, plot), not judged;
  - licensed radiated power uses the radio's device class (LTE mobile / portable / fixed, CBRS
    eud / catA / catB; the page assumes portable and EUD) and is judged for own designs too;
  - inputs the page defaults (grant gain, antenna type, grant exposure, mains) are required.

Regulatory numbers in the text come from rfcomp.limits.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Literal

from rfcomp.coloc.im import fmt_range, level_15209, part15_source, products
from rfcomp.coloc.mpe import Exposure, exposure, mpe_min_distance
from rfcomp.coloc.radios import Radio, containment_checks, radio_name, techs
from rfcomp.core.result import Check, Result
from rfcomp.core.units import DIPOLE_GAIN_DBI, js_str, js_to_fixed
from rfcomp.limits import load as load_limits

Use = Literal["mobile", "portable"]
Kind = Literal["ok", "chg", "full"]
LABEL = {
    "ok": "Module grant covers it",
    "chg": "Class II permissive change or change in FCC ID",
    "full": "Full certification (own FCC ID)",
}


def _minus(x: float) -> str:
    return ("−" if x < 0 else "") + js_str(abs(x))


@dataclass(frozen=True)
class PlanConfig:
    use: Use  # how people use the product
    separation_cm: float  # distance to people
    antenna_spacing_cm: float  # distance between the radios' antennas
    mains: bool  # powered from the AC mains
    product: str = ""


@dataclass(frozen=True)
class Path:
    i: int
    n: str
    kind: Kind
    label: str
    why: list[str]


@dataclass(frozen=True)
class Row:
    test: str
    applies: str
    config: str
    rule: str
    why: str
    who: str
    # MEASURE rows (products from `coloc im` on the configured channels) also carry:
    freq_mhz: str = ""  # product range, MHz
    radios_on: str = ""  # the radios transmitting, with their channels
    limit: str = ""  # the §15.209 level to verify


@dataclass(frozen=True)
class Plan:
    paths: list[Path]
    rows: list[Row]
    exp: Exposure | None  # None when a duty cycle is missing
    exp_ok: bool | None
    pairs: int
    coloc: bool
    use: Use
    d: float
    min_distance_cm: float | None
    power: dict[int, tuple[float, float | None, str, str, str | None]] = field(default_factory=dict)


def tech_tests(r: Radio) -> tuple[str, str]:
    """(rule, test list) for a radio's own certification test set (the page's techTests)."""
    lim = load_limits()
    fcc = lim.fcc
    h = js_str(fcc["measurementRange"]["harmonics"])
    nth = f"{h}{'nd' if h == '2' else 'rd' if h == '3' else 'th'}"
    if r.tech in ("halow", "wifi24"):
        return (
            "§15.247; KDB 558074",
            f"{js_str(lim.dts_bandwidth.nDb)} dB bandwidth, max conducted power, PSD, band edge "
            "(conducted and radiated restricted bands), conducted and radiated spurious to the "
            f"{nth} harmonic",
        )
    if r.tech == "wifi5":
        ebw = js_str(lim.function("uniiChecks")["ebwNDb"])
        return (
            "§15.407; KDB 789033; KDB 905462",
            f"{ebw} dB EBW and 99% OBW, power, PSD, unwanted emissions and restricted bands, "
            "frequency stability, DFS and TPC (U-NII-2A/2C)",
        )
    if r.tech == "cbrs":
        m = fcc["cbrs"]["mask"]
        levels = [
            m["nearDbmPerMHz"],
            m["farDbmPerMHz"],
            min(x["dbmPerMHz"] for x in m["additional"]),
        ]
        return (
            "Part 96 (§96.41); KDB 940660; WINNF-TS-0122 for CBSDs",
            f"EIRP per 10 MHz, emission mask ({'/'.join(_minus(x) for x in levels)} dBm/MHz), "
            "PAPR, occupied bandwidth, frequency stability; SAS/CBSD conformance if the device is "
            "a CBSD",
        )
    b = fcc["lte"]["bands"][techs()[r.tech].lteBand]
    mask = _minus(fcc["lte"]["mask"]["absDbm"])
    return (
        f"Part {b['part']} ({b['citePower']}, {b['citeMask']}); §2.1046–§2.1055; KDB 971168",
        f"{b['limitType']} vs {js_str(b['limitDbm'])} dBm, occupied bandwidth, band-edge mask "
        f"({mask} dBm), conducted and radiated spurious to the {nth} harmonic, frequency "
        f"stability{', PAPR' if b.get('paprDb') else ''}",
    )


def radiated_limit(r: Radio) -> tuple[float, float | None, str, str, str | None]:
    """(radiated dBm, limit dBm or None, ERP/EIRP, cite, note) for a licensed radio.

    LTE: the band's limit for the device class (lte.yaml lteDeviceClass), ERP below 1 GHz as the
    band states. CBRS: the class's EIRP per 10 MHz, scaled by 10·log10(B/10) above 10 MHz.
    """
    lim = load_limits()
    fcc = lim.fcc
    dc = getattr(r, "deviceClass", None)
    t = techs()[r.tech]
    assert r.pwr is not None and r.gain is not None
    if t.lteBand:
        b = fcc["lte"]["bands"][t.lteBand]
        kind = b["limitType"]
        rad = r.pwr + r.gain - (DIPOLE_GAIN_DBI if kind == "ERP" else 0)
        hi = t.tx[1] if (r.whole or t.tx is None) else r.fc + r.bw / 2  # type: ignore[index]
        o = lim.lte_device_class.overrides.get(t.lteBand, {}).get(dc or "portable")
        if o is not None and (o.aboveMHz is None or hi > o.aboveMHz):
            return rad, o.limitDbm, kind, f"47 CFR {o.cite}", o.note
        return rad, float(b["limitDbm"]), kind, f"47 CFR {b['citePower']}", None
    c = fcc["cbrs"]["classes"][dc or "eud"]
    per = lim.cbrs_total_eirp.perMHz
    lim_dbm = c["eirpDbmPer10MHz"] + 10 * math.log10(max(1, r.bw / per))
    return r.pwr + r.gain, lim_dbm, "EIRP", f"47 CFR {c['cite']}", None


def transmitters(radios: list[Radio]) -> list[Radio]:
    """The radios a plan covers: receive-only ones (GNSS) need no certification and the legacy
    planner does not list them."""
    return [r for r in radios if techs()[r.tech].tx is not None]


def build(radios: list[Radio], cfg: PlanConfig) -> Plan:
    """The page's build(): certification paths and the test matrix (whole bands)."""
    radios = transmitters(radios)
    lim = load_limits()
    fcc = lim.fcc
    whole = [r.model_copy(update={"whole": True}) for r in radios]
    use, d, spacing = cfg.use, cfg.separation_cm, cfg.antenna_spacing_cm
    simul = [(i, r) for i, r in enumerate(whole) if r.on]
    coloc = len(simul) > 1 and spacing < lim.colocation.colocatedSpacingCm
    missing_duty = any(r.duty is None for _, r in simul if techs()[r.tech].tx is not None)
    exp = None if missing_duty else exposure(whole, d, "mobile" if use == "mobile" else "portable")
    exp_ok = None if exp is None else exp.sum <= 1
    min_d = None if exp is None else mpe_min_distance(whole)
    name = [radio_name(whole, r, i) for i, r in enumerate(whole)]

    paths: list[Path] = []
    power: dict[int, tuple[float, float | None, str, str, str | None]] = {}
    for i, r in enumerate(whole):
        n = name[i]
        if techs()[r.tech].licensed:
            power[i] = radiated_limit(r)
        if getattr(r, "impl", None) == "own":
            paths.append(
                Path(
                    i, n, "full", LABEL["full"], ["Own radio design: no existing grant to rely on."]
                )
            )
            continue
        why: list[str] = []
        gain, grant = r.gain, getattr(r, "grantGain", None)
        assert gain is not None and grant is not None
        if gain > grant:
            why.append(
                f"Host antenna gain {js_str(gain)} dBi is above the grant's {js_str(grant)} dBi."
            )
        if not getattr(r, "sameType", True):
            why.append("Antenna type differs from those listed on the grant.")
        if use == "portable" and getattr(r, "grantExp", None) == "mobile":
            mob = js_str(fcc["rfExposure"]["mobileSeparationCm"])
            why.append(f"Portable use, but the grant assumes ≥ {mob} cm separation.")
        if coloc and r.on and exp is not None and not exp_ok:
            why.append(
                "Co-located simultaneous transmission is not excluded (exposure sum "
                f"{js_to_fixed(exp.sum, 2)} > 1)."
            )
        if i in power:
            rad, lim_dbm, kind, _, _ = power[i]
            if lim_dbm is not None and rad > lim_dbm:
                why.append(
                    f"{kind} {js_to_fixed(rad, 1)} dBm exceeds the {js_to_fixed(lim_dbm, 1)} dBm "
                    "limit: reduce power first."
                )
        if not why:
            excl = ""
            if coloc and r.on and exp is not None:
                excl = (
                    f"; simultaneous-transmission exposure excluded (sum {js_to_fixed(exp.sum, 2)})"
                )
            paths.append(
                Path(
                    i,
                    n,
                    "ok",
                    LABEL["ok"],
                    [
                        f"Antenna and use condition within the grant{excl}. Host integration "
                        "check per KDB 996369."
                    ],
                )
            )
        else:
            paths.append(Path(i, n, "chg", LABEL["chg"], why))

    rows: list[Row] = []

    def add(test: str, applies: str, config: str, rule: str, why: str, who: str) -> None:
        rows.append(Row(test, applies, config, rule, why, who))

    h = js_str(fcc["measurementRange"]["harmonics"])
    nth = f"{h}{'nd' if h == '2' else 'rd' if h == '3' else 'th'}"
    add(
        "Unintentional radiated emissions (Part 15B)",
        "Host",
        "All radios idle or receiving; worst-case host operating mode",
        "§15.109; ANSI C63.4",
        "The host’s digital circuitry is its own device and needs authorization (usually SDoC).",
        "Host maker (SDoC)",
    )
    if cfg.mains:
        add(
            "AC power-line conducted, digital",
            "Host",
            "Radios idle; host on its power supply via LISN",
            "§15.107",
            "Mains-powered host digital emissions, 150 kHz–30 MHz.",
            "Host maker (SDoC)",
        )
        p15 = [name[i] for i, r in enumerate(whole) if not techs()[r.tech].licensed]
        if p15:
            add(
                "AC power-line conducted, transmitting",
                ", ".join(p15),
                "Each Part 15 radio transmitting at max power, low/mid/high channel",
                "§15.207",
                "Part 15 transmitters powered from the mains must meet the AC conducted limits "
                "while transmitting.",
                "Host maker / lab",
            )
    for p in paths:
        r = whole[p.i]
        if p.kind == "ok":
            add(
                "Module integration spot check",
                p.n,
                "Radio transmitting at max power on low/mid/high channels with the final antenna; "
                f"radiated emissions scan to the {nth} harmonic",
                "§15.212; KDB 996369 D04",
                "Confirms the module still complies in this host (enclosure, antenna placement, "
                "grounding).",
                "Host maker / lab",
            )
        else:
            rule, tests = tech_tests(r)
            add(
                "Full certification test set"
                if p.kind == "full"
                else "Class II permissive change tests",
                p.n,
                tests,
                rule,
                " ".join(p.why),
                "You (new FCC ID)"
                if p.kind == "full"
                else "Module grantee, or you after a change in FCC ID (§2.933)",
            )

    prods = products(whole)
    pairs: dict[str, list] = {}
    for q in prods:
        if q.sev == 2 and len(q.srcs) == 2:
            key = "+".join(sorted(str(s) for s in q.srcs))  # JS default sort: as strings
            pairs.setdefault(key, []).append(q)
    for key, ps in pairs.items():
        names = [name[int(s)] for s in key.split("+")]
        ex = [
            f"{q.label} → {js_to_fixed(q.rng[0], 0)}–{js_to_fixed(q.rng[1], 0)} MHz (restricted "
            f"{js_str(q.restricted[0][0])}–{js_str(q.restricted[0][1])})"
            for q in sorted(ps, key=lambda q: q.order)[:3]
        ]
        more = f"; +{len(ps) - 3} more" if len(ps) > 3 else ""
        add(
            "Radiated spurious, simultaneous transmission",
            " + ".join(names),
            "Both at max power at the same time; choose channels that put these products inside "
            f"the restricted band: {'; '.join(ex)}{more}",
            "§15.205 / §15.209; KDB 996369; ANSI C63.10"
            + ("; §2.1053" if any(q.licensed for q in ps) else ""),
            f"{len(ps)} intermod product{'s' if len(ps) > 1 else ''} from this pair can land in "
            "restricted bands; neither module’s own report covers them.",
            "Host maker / lab",
        )
    harm = [q for q in prods if q.sev == 2 and len(q.srcs) == 1]
    for p in paths:
        if p.kind == "ok":
            continue
        hs = [q for q in harm if q.srcs[0] == p.i]
        if hs:
            add(
                "Harmonics in restricted bands (re-verify with final antenna)",
                p.n,
                "; ".join(
                    f"{q.label}: {js_to_fixed(q.rng[0], 0)}–{js_to_fixed(q.rng[1], 0)} MHz"
                    for q in hs[:4]
                ),
                "§15.205 / §15.209 / §15.33; §2.1053",
                "Antenna or design change means the radio’s own harmonic results no longer apply "
                "as-is.",
                "Grantee or you",
            )

    # products `coloc im` marks MEASURE (Part 15 source in a restricted band), on the configured
    # channels: one radiated-spurious row each, with the radios to switch on and the level
    on_names = [radio_name(radios, r, i) for i, r in enumerate(radios)]
    for q in products(radios):
        if not q.restricted or not part15_source(radios, q):
            continue

        def chan(r: Radio) -> str:
            return "its whole band" if r.whole else f"{js_str(r.fc)} MHz ({js_str(r.bw)} MHz)"

        chans = ", ".join(f"{on_names[i]} on {chan(radios[i])}" for i in q.srcs)
        both = len(q.srcs) > 1
        bands = "; ".join(f"{js_str(b[0])}–{js_str(b[1])}" for b in q.restricted)
        levels = "; ".join(level_15209(b[0], b[1]) for b in q.restricted)
        dist = js_str(fcc["generalLimits15209"]["distanceM"])
        rows.append(
            Row(
                test=f"Radiated spurious, restricted band: {q.label}",
                applies=" + ".join(on_names[i] for i in q.srcs),
                config=f"{chans}, max power{' at the same time' if both else ''}; measure "
                f"{fmt_range(q.rng)} MHz (restricted {bands} MHz)",
                rule="§15.205 / §15.209; ANSI C63.10" + ("; KDB 996369" if both else ""),
                why="Lands in a restricted band; its level must be ≤ the §15.209 limit at "
                f"{dist} m.",
                who="Host maker / lab",
                freq_mhz=fmt_range(q.rng),
                radios_on=chans,
                limit=f"≤ {levels} at {dist} m",
            )
        )

    sim_names = ", ".join(name[i] for i, _ in simul) or "All radios"
    d_s = js_str(d)
    if exp is None:
        add(
            "RF exposure: not evaluated",
            sim_names,
            "Give duty_pct for every simultaneous transmitter",
            "§1.1307(b)(3); §1.1310; KDB 447498",
            "The exposure sum needs each radio's time-averaged power.",
            "Host maker",
        )
    elif use == "mobile":
        assert min_d is not None
        add(
            "RF exposure: MPE with simultaneous transmission",
            sim_names,
            f"Calculation at {d_s} cm; sum of ratios {js_to_fixed(exp.sum, 3)}; minimum separation "
            f"{js_to_fixed(min_d, 1)} cm",
            "§1.1310; §2.1091; KDB 447498",
            "Sum ≤ 1: document in the RF exposure exhibit and state the separation in the manual."
            if exp_ok
            else "Sum > 1: increase separation, reduce power/duty, or prevent simultaneous "
            "transmission.",
            "Host maker",
        )
    else:
        sar = js_str(fcc["rfExposure"]["sarWPerKg"])
        add(
            "RF exposure: SAR test exemption" if exp_ok else "RF exposure: SAR testing",
            sim_names,
            f"Exemption calculation at {d_s} cm; sum {js_to_fixed(exp.sum, 3)}"
            if exp_ok
            else f"SAR per radio at {d_s} cm and the worst body positions, then "
            f"simultaneous-transmission SAR sum (≤ {sar} W/kg) or SPLSR",
            "§1.1307(b)(3); KDB 447498" if exp_ok else "§2.1093; KDB 865664; KDB 447498",
            "Each radio’s fraction of its exemption threshold sums to ≤ 1."
            if exp_ok
            else f"Exemption sum {js_to_fixed(exp.sum, 2)} > 1, so SAR must be measured.",
            "Lab",
        )
    ids = ", ".join(
        f"“Contains FCC ID: {getattr(r, 'fccId', '') or 'XXXXX'}”"
        for r in whole
        if getattr(r, "impl", None) == "module"
    )
    if use == "mobile":
        mob = fcc["rfExposure"]["mobileSeparationCm"]
        sep = f"≥ {js_str(max(mob, math.ceil(min_d)) if min_d is not None else mob)} cm separation"
    else:
        sep = "portable use"
    add(
        "Labeling and user information",
        "Host",
        f"{ids}; RF exposure statement ({sep}); co-location statement",
        "§2.925; §15.19; §15.21; KDB 784748",
        "Each module’s FCC ID must be visible on the host, with the required compliance and "
        "exposure statements.",
        "Host maker",
    )
    return Plan(paths, rows, exp, exp_ok, len(pairs), coloc, use, d, min_d, power)


@dataclass(frozen=True)
class PlanRun:
    result: Result
    plan: Plan
    radios: list[Radio]
    cfg: PlanConfig


def evaluate(radios: list[Radio], cfg: PlanConfig) -> PlanRun:
    """The test plan plus rfcomp's checks (each condition of a module grant is its own check)."""
    lim = load_limits()
    if not cfg.separation_cm >= lim.sar_exemption.dMinCm:
        raise ValueError(f"separation must be at least {lim.sar_exemption.dMinCm:g} cm")
    if cfg.antenna_spacing_cm < 0:
        raise ValueError("antenna spacing must be ≥ 0 cm")
    radios = transmitters(radios)
    plan = build(radios, cfg)
    review_exp = lim.section_meta("rfExposure").review
    checks: list[Check] = containment_checks(radios)
    grant_cite = "47 CFR §2.1043; §15.212; KDB 996369"
    mob_s = js_str(lim.fcc["rfExposure"]["mobileSeparationCm"])
    for p in plan.paths:
        r = radios[p.i]
        if getattr(r, "impl", None) == "module":
            gain, grant = r.gain, getattr(r, "grantGain", None)
            assert gain is not None and grant is not None
            checks.append(
                Check.at_most(
                    f"Antenna gain vs grant: {p.n}",
                    gain,
                    grant,
                    grant_cite,
                    "dBi",
                    note=None
                    if gain <= grant
                    else "Higher gain than the grant lists: Class II permissive change.",
                    detail={"key": "grant_gain", "radio": p.i},
                )
            )
            same = bool(getattr(r, "sameType", False))
            checks.append(
                Check(
                    label=f"Antenna type vs grant: {p.n}",
                    value=None,
                    limit=None,
                    margin=None,
                    passed=same,
                    cite=grant_cite,
                    unit="",
                    sense="info",
                    note=None if same else "Antenna type differs from those listed on the grant.",
                    detail={"key": "grant_antenna_type", "radio": p.i, "sameType": same},
                )
            )
            ok = not (cfg.use == "portable" and getattr(r, "grantExp", None) == "mobile")
            checks.append(
                Check(
                    label=f"Use condition vs grant: {p.n}",
                    value=None,
                    limit=None,
                    margin=None,
                    passed=ok,
                    cite="47 CFR §2.1043; §2.1091; §2.1093",
                    unit="",
                    sense="info",
                    review=review_exp,
                    note=None
                    if ok
                    else f"Portable use, but the grant assumes ≥ {mob_s} cm separation (mobile).",
                    detail={
                        "key": "grant_exposure",
                        "radio": p.i,
                        "use": cfg.use,
                        "grantExp": getattr(r, "grantExp", None),
                    },
                )
            )
        if p.i in plan.power:
            rad, lim_dbm, kind, cite, note = plan.power[p.i]
            sec = "lte" if techs()[r.tech].lteBand else "cbrs"
            review = lim.section_meta(sec).review or (sec == "lte" and lim.lte_device_class.review)
            label = f"{kind}: {p.n}"
            detail = {
                "key": "radiated_power",
                "radio": p.i,
                "type": kind,
                "deviceClass": getattr(r, "deviceClass", None),
            }
            if lim_dbm is None:
                checks.append(
                    Check.info(
                        label, rad, cite, "dBm", na=True, review=review, note=note, detail=detail
                    )
                )
            else:
                checks.append(
                    Check.at_most(label, rad, lim_dbm, cite, "dBm", review=review, detail=detail)
                )
    sum_cite = (
        "47 CFR §1.1310; §2.1091" if cfg.use == "mobile" else "47 CFR §1.1307(b)(3)(ii)(B); §2.1093"
    )
    exp = plan.exp
    detail = {
        "key": "exposure_sum",
        "colocated": plan.coloc,
        "use": cfg.use,
        "separationCm": cfg.separation_cm,
    }
    if exp is None:
        checks.append(
            Check.info(
                "Sum of exposure ratios",
                None,
                sum_cite,
                "ratio",
                na=True,
                review=review_exp,
                note="Not evaluated: give duty_pct for every simultaneous transmitter.",
                detail=detail,
            )
        )
    elif math.isfinite(exp.sum):
        checks.append(
            Check.at_most(
                "Sum of exposure ratios",
                exp.sum,
                1.0,
                sum_cite,
                "ratio",
                review=review_exp,
                detail=detail,
            )
        )
    else:
        checks.append(
            Check(
                label="Sum of exposure ratios",
                value=None,
                limit=1.0,
                margin=None,
                passed=False,
                cite=sum_cite,
                unit="ratio",
                sense="max",
                review=review_exp,
                note="A radio is outside the SAR-exemption formula's range: SAR testing.",
                detail=detail,
            )
        )
    return PlanRun(Result(tech="coloc-plan", checks=checks), plan, radios, cfg)
