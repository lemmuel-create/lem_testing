"""RF exposure for simultaneous transmission.

Legacy RF.coloc mpeLimit, powerDensity, sarExemptionMw, exposure and mpeMinDistance. General
population / uncontrolled limits; all constants come from rfcomp.limits.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from rfcomp.coloc.radios import Radio, containment_checks, radio_name, tx_range
from rfcomp.core.result import Check, Result
from rfcomp.core.units import DIPOLE_GAIN_DBI, dbm_to_mw, js_str
from rfcomp.limits import load as load_limits

Mode = Literal["mobile", "portable"]


def mpe_limit(f_mhz: float) -> float:
    """MPE power-density limit, mW/cm² (§1.1310 Table 1(B))."""
    return load_limits().mpe_table(f_mhz)


def power_density(eirp_mw: float, r_cm: float) -> float:
    """Far-field power density, mW/cm², from EIRP (mW) at distance r (cm)."""
    return eirp_mw / (4 * math.pi * r_cm * r_cm)


def sar_exemption_mw(f_mhz: float, d_cm: float) -> float | None:
    """SAR test-exemption threshold P_th (mW) per §1.1307(b)(3)(i)(B).

    None outside the formula's range.
    """
    p = load_limits().sar_exemption
    f = f_mhz / 1000
    if f < p.fMinGHz or f > p.fMaxGHz or d_cm < p.dMinCm or d_cm > p.dMaxCm:
        return None
    erp20 = p.erp20LowMwPerGHz * f if f < p.splitGHz else p.erp20HighMw
    if d_cm > p.refDistanceCm:
        return erp20
    x = -math.log10(p.xConst / (erp20 * math.sqrt(f)))
    return erp20 * math.pow(d_cm / p.refDistanceCm, x)


@dataclass(frozen=True)
class ExposureRow:
    i: int
    name: str
    f: float
    cond_mw: float
    eirp_mw: float
    erp_mw: float
    limit: float | None
    ratio: float
    basis: str
    s: float | None = None  # mobile: power density, mW/cm²
    sar: float | None = None  # measured SAR, W/kg
    p_avail: float | None = None  # portable: max(conducted, ERP), mW
    pth: float | None = None  # portable: exemption threshold, mW


@dataclass(frozen=True)
class Exposure:
    rows: list[ExposureRow]
    sum: float


def exposure(radios: list[Radio], d_cm: float, mode: Mode) -> Exposure:
    """Per-radio exposure ratios at separation d_cm and their sum (sum ≤ 1 → compliant / exempt).

    Uses the lowest frequency of each radio's range and time-averaged power (duty %).
    mobile: power density vs MPE. portable: max(conducted, ERP) vs P_th, or measured SAR vs
    the SAR limit when given.
    """
    sar_limit = load_limits().fcc["rfExposure"]["sarWPerKg"]
    rows: list[ExposureRow] = []
    for i, r in enumerate(radios):
        rng = tx_range(r)
        if rng is None:
            continue
        f = rng[0]
        duty = max(0.0, min(100.0, 100.0 if r.duty is None else r.duty)) / 100
        assert r.pwr is not None and r.gain is not None
        cond = dbm_to_mw(r.pwr) * duty
        eirp = dbm_to_mw(r.pwr + r.gain) * duty
        erp = dbm_to_mw(r.pwr + r.gain - DIPOLE_GAIN_DBI) * duty
        common = dict(
            i=i, name=radio_name(radios, r, i), f=f, cond_mw=cond, eirp_mw=eirp, erp_mw=erp
        )
        if mode == "mobile":
            s = power_density(eirp, d_cm)
            lim = mpe_limit(f)
            rows.append(ExposureRow(**common, s=s, limit=lim, ratio=s / lim, basis="MPE"))
        elif r.sar is not None and r.sar > 0:
            rows.append(
                ExposureRow(
                    **common,
                    sar=r.sar,
                    limit=sar_limit,
                    ratio=r.sar / sar_limit,
                    basis="Measured SAR",
                )
            )
        else:
            p_avail = max(cond, erp)
            pth = sar_exemption_mw(f, d_cm)
            ratio = p_avail / pth if pth else math.inf
            rows.append(
                ExposureRow(
                    **common,
                    p_avail=p_avail,
                    pth=pth,
                    limit=pth,
                    ratio=ratio,
                    basis="SAR exemption",
                )
            )
    total = 0.0
    for row in rows:
        total = total + row.ratio
    return Exposure(rows, total)


def mpe_min_distance(radios: list[Radio]) -> float:
    """Separation (cm) where the mobile MPE sum of ratios reaches 1 (ratios scale as 1/r²)."""
    return math.sqrt(exposure(radios, 1, "mobile").sum)


# ---------------------------------------------------------------------------------------------
# Page-level port of legacy tools/coloc-mpe: per-radio exposure ratios and their sum as checks.
# ---------------------------------------------------------------------------------------------

BASIS_CITE = {"MPE": "mpe", "SAR exemption": "sar", "Measured SAR": "sar_measured"}


def _cites() -> dict[str, str]:
    lim = load_limits()
    return {
        "mpe": f"47 CFR {lim.mpe_table.cite.removeprefix('47 CFR ')}",
        "sar": f"47 CFR {lim.sar_exemption.cite.removeprefix('47 CFR ')}",
        "sar_measured": "47 CFR §1.1310(c); §2.1093",
        "sum_mobile": "47 CFR §1.1310; §2.1091",
        "sum_portable": "47 CFR §1.1307(b)(3)(ii)(B); §2.1093",
    }


def result_text(sum_ratio: float, mode: Mode, any_sar: bool) -> str:
    """The page's Result card."""
    ok = sum_ratio <= 1
    if mode == "mobile":
        return "MPE compliant" if ok else "Exceeds MPE"
    return ("SAR sum OK" if any_sar else "SAR test exempt") if ok else "SAR evaluation needed"


def result_note(sum_ratio: float, mode: Mode, d_cm: float) -> str:
    """The page's Result card note."""
    ok = sum_ratio <= 1
    if mode == "mobile":
        return (
            "Document the calculation in the RF exposure report"
            if ok
            else "Increase separation, reduce power/duty, or stop simultaneous Tx"
        )
    s = (
        "Document the exemption calculation per §1.1307(b)(3)"
        if ok
        else "Measure SAR (KDB 865664), then sum measured values; likely a Class II change for "
        "modules"
    )
    if d_cm >= load_limits().fcc["rfExposure"]["mobileSeparationCm"]:
        mob = js_str(load_limits().fcc["rfExposure"]["mobileSeparationCm"])
        s += f". Note: at {mob} cm or more, mobile (MPE) rules normally apply."
    return s


@dataclass(frozen=True)
class MpeConfig:
    mode: Mode  # mobile (MPE) or portable (SAR exemption / measured SAR)
    separation_cm: float  # distance to people; the formulas need ≥ 0.5 cm


@dataclass(frozen=True)
class MpeRun:
    result: Result
    exposure: Exposure | None  # None when a duty cycle is missing (sum N/A)
    radios: list[Radio]
    cfg: MpeConfig
    min_distance_cm: float | None
    missing_duty: list[str]

    def rows(self) -> list[dict[str, object]]:
        """Per-radio exposure table (the page's CSV columns plus the inputs behind each ratio)."""
        if self.exposure is None:
            return []
        out: list[dict[str, object]] = []
        for x in self.exposure.rows:
            out.append(
                {
                    "radio": x.name,
                    "frequency_MHz": x.f,
                    "conducted_mW": x.cond_mw,
                    "eirp_mW": x.eirp_mw,
                    "erp_mW": x.erp_mw,
                    "basis": x.basis,
                    "power_density_mW_cm2": x.s,
                    "mpe_limit_mW_cm2": x.limit if x.basis == "MPE" else None,
                    "available_mW": x.p_avail,
                    "p_th_mW": x.pth,
                    "sar_W_kg": x.sar,
                    "ratio": x.ratio if math.isfinite(x.ratio) else None,
                }
            )
        return out


def evaluate(radios: list[Radio], cfg: MpeConfig) -> MpeRun:
    """Simultaneous-transmission RF exposure: per-radio ratios and their sum (≤ 1).

    Radios without a duty cycle make their ratio and the sum N/A (the page assumes 100 %).
    """
    lim = load_limits()
    if not cfg.separation_cm >= lim.sar_exemption.dMinCm:
        raise ValueError(f"separation must be at least {lim.sar_exemption.dMinCm:g} cm")
    review = lim.section_meta("rfExposure").review
    cites = _cites()
    checks: list[Check] = containment_checks(radios)
    on = [(i, r) for i, r in enumerate(radios) if tx_range(r) is not None]
    missing = [radio_name(radios, r, i) for i, r in on if r.duty is None]
    exp = None if missing else exposure(radios, cfg.separation_cm, cfg.mode)
    if exp is None:
        for i, r in on:
            if r.duty is None:
                checks.append(
                    Check.info(
                        f"Exposure ratio: {radio_name(radios, r, i)}",
                        None,
                        cites["mpe" if cfg.mode == "mobile" else "sar"],
                        "ratio",
                        na=True,
                        review=review,
                        note="Not evaluated: give duty_pct (time-averaged duty cycle, 0–100).",
                        detail={"key": "exposure", "radio": i},
                    )
                )
    else:
        for x in exp.rows:
            finite = math.isfinite(x.ratio)
            detail = {
                "key": "exposure",
                "radio": x.i,
                "basis": x.basis,
                "fMHz": x.f,
                "condMw": x.cond_mw,
                "eirpMw": x.eirp_mw,
                "erpMw": x.erp_mw,
                "sMwPerCm2": x.s,
                "limit": x.limit,
                "pAvailMw": x.p_avail,
                "pthMw": x.pth,
                "sarWPerKg": x.sar,
            }
            cite = cites[BASIS_CITE[x.basis]]
            if finite:
                checks.append(
                    Check.at_most(
                        f"Exposure ratio: {x.name}",
                        x.ratio,
                        1.0,
                        cite,
                        "ratio",
                        review=review,
                        detail=detail,
                    )
                )
            else:
                p = lim.sar_exemption
                checks.append(
                    Check(
                        label=f"Exposure ratio: {x.name}",
                        value=None,
                        limit=1.0,
                        margin=None,
                        passed=False,
                        cite=cite,
                        unit="ratio",
                        sense="max",
                        review=review,
                        note=(
                            f"No SAR test exemption: P_th is defined only for {p.fMinGHz:g}–"
                            f"{p.fMaxGHz:g} GHz at {p.dMinCm:g}–{p.dMaxCm:g} cm."
                        ),
                        detail=detail,
                    )
                )
    sum_cite = cites["sum_mobile" if cfg.mode == "mobile" else "sum_portable"]
    if exp is None:
        checks.append(
            Check.info(
                "Sum of exposure ratios",
                None,
                sum_cite,
                "ratio",
                na=True,
                review=review,
                note=f"Not evaluated: duty_pct missing for {', '.join(missing)}.",
                detail={"key": "exposure_sum"},
            )
        )
        min_d = None
    else:
        any_sar = any(x.basis == "Measured SAR" for x in exp.rows)
        detail = {
            "key": "exposure_sum",
            "mode": cfg.mode,
            "separationCm": cfg.separation_cm,
            "result": result_text(exp.sum, cfg.mode, any_sar),
            "transmitters": len(exp.rows),
        }
        note = result_note(exp.sum, cfg.mode, cfg.separation_cm)
        if math.isfinite(exp.sum):
            checks.append(
                Check.at_most(
                    "Sum of exposure ratios",
                    exp.sum,
                    1.0,
                    sum_cite,
                    "ratio",
                    review=review,
                    note=note,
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
                    review=review,
                    note=note,
                    detail=detail,
                )
            )
        min_d = mpe_min_distance(radios)
        checks.append(
            Check.info(
                "Minimum separation (MPE)",
                min_d,
                cites["sum_mobile"],
                "cm",
                review=review,
                note="Where the mobile MPE sum of ratios reaches 1.",
                detail={"key": "mpe_min_distance"},
            )
        )
    return MpeRun(Result(tech="coloc-mpe", checks=checks), exp, radios, cfg, min_d, missing)
