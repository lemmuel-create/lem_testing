"""CBRS 3550–3700 MHz checks (47 CFR Part 96).

Port of legacy/rf-lab/tools/cbrs-mask (status `review`); values are checked against the golden
cases in tests/golden/cbrs/. Intentional differences from the page (docs/MIGRATION_PLAN.md):
  - channel containment in 3550–3700 MHz is a new check;
  - the page's single EIRP card is split: max EIRP in any 10 MHz and (CBSD) max EIRP in any
    1 MHz are separate checks;
  - the emission mask judges only fully covered windows (the page scales partial windows at the
    trace ends) and is N/A, never PASS, until the trace covers every mask segment;
  - EUD ACLR is N/A when the trace does not cover both adjacent channels;
  - PAPR is an input (`papr_db`); a CBSD without one is N/A.
"""

from __future__ import annotations

import math
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, model_validator

from rfcomp.core.measure import channel_power, n_db_bandwidth, obw
from rfcomp.core.result import Check, Result
from rfcomp.core.trace import Trace
from rfcomp.limits import Limits, load

SECTION = "cbrs"
OBW_FRAC = 0.99
LEGACY_E10_STRIDE = 4  # the legacy page evaluates the 10 MHz / 1 MHz windows at every 4th point


class CbrsConfig(BaseModel):
    """Analysis settings. Limits come from cbrs.yaml; cable loss goes in the trace offset."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    device_class: Literal["eud", "catA", "catB"]
    bw_mhz: float
    antenna_gain_dbi: float
    low_mhz: float | None = None  # assigned lower channel edge
    center_mhz: float | None = None  # or the channel centre
    papr_db: float | None = None  # measured PAPR at 0.1 % CCDF
    rbw_hz: float | None = None  # overrides trace.rbw

    @model_validator(mode="after")
    def _one_position(self) -> CbrsConfig:
        if (self.low_mhz is None) == (self.center_mhz is None):
            raise ValueError("give exactly one of low_mhz or center_mhz")
        return self

    def edges(self) -> tuple[float, float]:
        lo = self.low_mhz if self.low_mhz is not None else self.center_mhz - self.bw_mhz / 2  # type: ignore[operator]
        hi = lo + self.bw_mhz if self.low_mhz is not None else self.center_mhz + self.bw_mhz / 2  # type: ignore[operator]
        return lo, hi


# --- window power (legacy windowPower, exact operation order) ------------------------------------
class _Windows:
    """Power in a window centred on each trace point, from running prefix sums (legacy page)."""

    def __init__(self, f: np.ndarray, a: np.ndarray, rbw_hz: float) -> None:
        self.n = len(f)
        self.df = (float(f[-1]) - float(f[0])) / (self.n - 1) * 1e6
        # scalar libm per element, as the legacy Math.pow loop: numpy's vectorised power/log10
        # pick CPU-specific SIMD kernels, which moved at-limit verdicts by 1 ulp between runners
        terms = np.array([math.pow(10.0, v / 10) / rbw_hz * self.df for v in a.tolist()])
        self.pre = np.concatenate(([0.0], np.cumsum(terms)))

    def half(self, w_hz: float) -> int:
        x = w_hz / self.df / 2
        return max(0, math.floor(x + 0.5))  # JS Math.round

    def level(self, idx: np.ndarray, w_hz: float) -> tuple[np.ndarray, np.ndarray]:
        """(dBm in the window, window fully inside the trace) for each index; partial windows are
        scaled to w_hz like the legacy page."""
        h = self.half(w_hz)
        lo = np.maximum(0, idx - h)
        hi = np.minimum(self.n, idx + h + 1)
        p = (self.pre[hi] - self.pre[lo]) * (w_hz / ((hi - lo) * self.df))
        lvl = np.array([10 * math.log10(x) if x > 0 else -math.inf for x in p.tolist()])
        return lvl, (idx - h >= 0) & (idx + h + 1 <= self.n)


# --- mask ---------------------------------------------------------------------------------------
def _mask_rule(lim: Limits) -> dict:
    return lim.fcc[SECTION]["mask"]


def mask_limit(
    f: float, lo: float, hi: float, bw: float, cbsd: bool, limits: Limits | None = None
) -> tuple[float, str] | None:
    """(dBm/MHz, segment) at f for channel [lo, hi]; None inside the channel (§96.41(e))."""
    m = _mask_rule(limits or load())
    if lo <= f <= hi:
        return None
    d = lo - f if f < lo else f - hi
    near = m["nearWithinMHz"]["cbsd"] if cbsd else bw
    side = "below" if f < lo else "above"
    if d <= near:
        lim_v, seg = (
            m["nearDbmPerMHz"],
            f"{m['nearDbmPerMHz']:g} dBm/MHz within {near:g} MHz {side} the channel",
        )
    else:
        lim_v, seg = (
            m["farDbmPerMHz"],
            f"{m['farDbmPerMHz']:g} dBm/MHz beyond {near:g} MHz {side} the channel",
        )
    for x in m["additional"]:
        if (f < x["belowMHz"] or f > x["aboveMHz"]) and x["dbmPerMHz"] < lim_v:
            edge = f"below {x['belowMHz']:g}" if f < x["belowMHz"] else f"above {x['aboveMHz']:g}"
            lim_v, seg = x["dbmPerMHz"], f"{x['dbmPerMHz']:g} dBm/MHz {edge} MHz"
    return lim_v, seg


def mask_required_span(
    lo: float, hi: float, bw: float, cbsd: bool, limits: Limits | None = None
) -> tuple[float, float]:
    """Trace span needed to judge every mask segment: one mask window past the outermost step."""
    lim = limits or load()
    m = _mask_rule(lim)
    w = lim.cbrs_measurement.maskWindowMHz
    near = m["nearWithinMHz"]["cbsd"] if cbsd else bw
    low_steps = [lo - near] + [x["belowMHz"] for x in m["additional"] if x["belowMHz"] < lo]
    high_steps = [hi + near] + [x["aboveMHz"] for x in m["additional"] if x["aboveMHz"] > hi]
    return min(low_steps) - w, max(high_steps) + w


# --- evaluate -----------------------------------------------------------------------------------
def _cfr(lim: Limits, *paras: str) -> str:
    title = lim.fcc[SECTION]["cite"].split("Part")[0].strip()  # "47 CFR"
    return f"{title} {', '.join(paras)}"


def evaluate(trace: Trace, cfg: CbrsConfig, limits: Limits | None = None) -> Result:
    """Run every CBRS check on an analyzer trace (MHz, conducted dBm per RBW, offset applied)."""
    lim = limits or load()
    sec = lim.fcc[SECTION]
    meas = lim.cbrs_measurement
    m = sec["mask"]
    cls = sec["classes"][cfg.device_class]
    cbsd = bool(cls["cbsd"])
    if cfg.bw_mhz not in sec["bwsMHz"]:
        raise ValueError(f"bandwidth {cfg.bw_mhz:g} MHz is not one of {sec['bwsMHz']}")
    rbw = cfg.rbw_hz if cfg.rbw_hz is not None else trace.rbw
    if not rbw:
        raise ValueError("trace RBW is required (set trace.rbw or cfg.rbw_hz)")
    f, a = np.asarray(trace.f, dtype=float), np.asarray(trace.a, dtype=float)
    lo, hi = cfg.edges()
    bw = cfg.bw_mhz
    path = cfg.antenna_gain_dbi
    f0, f1 = float(f[0]), float(f[-1])
    checks: list[Check] = []

    # channel inside the band (intentional addition)
    band_lo, band_hi = sec["band"]["loMHz"], sec["band"]["hiMHz"]
    clear = min(lo - band_lo, band_hi - hi)
    checks.append(
        Check(
            label="Channel in 3550–3700 MHz",
            value=clear,
            limit=0.0,
            margin=clear,
            passed=lo >= band_lo and hi <= band_hi,
            cite=sec["cite"],
            unit="MHz",
            sense="min",
            detail={
                "key": "channel",
                "loMHz": lo,
                "hiMHz": hi,
                "bandLoMHz": band_lo,
                "bandHiMHz": band_hi,
                "deviceClass": cfg.device_class,
                "cbsd": cbsd,
                "bwMHz": bw,
            },
        )
    )

    win = _Windows(f, a, rbw)
    stride = np.arange(0, win.n, LEGACY_E10_STRIDE)
    e10_lv, _ = win.level(stride, meas.eirpWindowMHz * 1e6)
    e1_lv, _ = win.level(stride, meas.psdWindowMHz * 1e6)
    e10 = float(np.max(e10_lv + path))
    e1 = float(np.max(e1_lv + path))
    i10 = int(stride[int(np.argmax(e10_lv + path))])
    i1 = int(stride[int(np.argmax(e1_lv + path))])

    eirp_lim = cls["eirpDbmPer10MHz"]
    checks.append(
        Check.at_most(
            label="Max EIRP in any 10 MHz",
            value=e10,
            limit=eirp_lim,
            cite=_cfr(lim, cls["cite"]),
            unit="dBm",
            detail={
                "key": "eirp10",
                "atMHz": float(f[i10]),
                "windowMHz": meas.eirpWindowMHz,
                "rbwHz": rbw,
                "gainDbi": path,
            },
        )
    )
    psd_lim = cls["psdDbmPerMHz"]
    psd_detail = {"key": "psd1", "atMHz": float(f[i1]), "windowMHz": meas.psdWindowMHz}
    if psd_lim is None:
        checks.append(
            Check.info(
                "Max EIRP in any 1 MHz", e1, "No PSD limit for EUDs", "dBm/MHz", detail=psd_detail
            )
        )
    else:
        checks.append(
            Check.at_most(
                label="Max EIRP in any 1 MHz",
                value=e1,
                limit=psd_lim,
                cite=_cfr(lim, cls["cite"]),
                unit="dBm/MHz",
                detail=psd_detail,
            )
        )

    pow_ch = channel_power(f, a, rbw, lo, hi)
    total = pow_ch + path
    ref = lim.cbrs_total_eirp_dbm(eirp_lim, bw)
    checks.append(
        Check.info(
            "Total EIRP",
            total,
            _cfr(lim, cls["cite"]),
            "dBm",
            note=f"Not judged; reference {eirp_lim:g} + 10·log10({bw:g}/10) = {ref:.2f} dBm "
            f"(the limit is a density, judged per {meas.eirpWindowMHz:g} MHz)",
            detail={"key": "total_eirp", "conductedDbm": pow_ch, "referenceDbm": ref},
        )
    )

    # emission mask
    ebw = n_db_bandwidth(f, a, meas.ebwNDb)
    near_bw = max(m["nearEdgeRbwFracOfEbw"] * ebw.bw_hz, meas.nearEdgeMinRbwHz)
    mbw_far = meas.maskWindowMHz * 1e6
    idx, lims, segs, mbws = [], [], [], []
    for i in range(win.n):
        fi = float(f[i])
        ml = mask_limit(fi, lo, hi, bw, cbsd, lim)
        if ml is None:
            continue
        d = lo - fi if fi < lo else fi - hi
        mbw = near_bw if d <= m["nearEdgeWidthMHz"] else mbw_far
        if d * 1e6 < mbw / 2:
            continue
        idx.append(i)
        lims.append(ml[0])
        segs.append(ml[1])
        mbws.append(mbw)
    idx_a, lims_a, mbws_a = np.array(idx, dtype=int), np.array(lims, dtype=float), np.array(mbws)
    lvl = np.empty(len(idx_a))
    full = np.zeros(len(idx_a), dtype=bool)
    for w in (near_bw, mbw_far):
        sel = mbws_a == w
        if sel.any():
            lvl[sel], full[sel] = win.level(idx_a[sel], w)
    margins = lims_a - lvl

    def worst(sel: np.ndarray) -> dict | None:
        if not sel.any():
            return None
        k = int(np.flatnonzero(sel)[int(np.argmin(margins[sel]))])
        return {
            "margin": float(margins[k]),
            "atMHz": float(f[idx_a[k]]),
            "levelDbm": float(lvl[k]),
            "limitDbmPerMHz": float(lims_a[k]),
            "windowHz": float(mbws_a[k]),
            "segment": segs[k],
        }

    legacy = worst(np.ones(len(idx_a), dtype=bool))  # the page's result (partial windows scaled)
    judged = worst(full)
    need_lo, need_hi = mask_required_span(lo, hi, bw, cbsd, lim)
    covered = f0 <= need_lo and f1 >= need_hi
    mask_detail: dict = {
        "key": "mask",
        "nearWindowHz": near_bw,
        "ebwHz": ebw.bw_hz,
        "requiredLoMHz": need_lo,
        "requiredHiMHz": need_hi,
        "covered": covered,
        "judgedPoints": int(full.sum()),
        "legacy": legacy,
    }
    if judged:
        mask_detail.update(
            {"atMHz": judged["atMHz"], "segment": judged["segment"], "windowHz": judged["windowHz"]}
        )
    failed = judged is not None and judged["margin"] < 0
    widen = (
        f"Widen the span to {min(f0, need_lo):.3f}–{max(f1, need_hi):.3f} MHz "
        f"(trace {f0:.3f}–{f1:.3f} MHz); mask segments outside it are not judged."
    )
    if failed or covered:
        note = f"Worst at {judged['atMHz']:.3f} MHz: {judged['segment']}" if judged else None
        if failed and not covered:
            note = f"{note}. {widen}"
        checks.append(
            Check(
                label="Emission mask",
                value=judged["levelDbm"] if judged else None,
                limit=judged["limitDbmPerMHz"] if judged else None,
                margin=judged["margin"] if judged else None,
                passed=not failed,
                cite=_cfr(lim, m["cite"]),
                unit="dBm",
                sense="max",
                note=note,
                detail=mask_detail,
            )
        )
    else:
        checks.append(
            Check(
                label="Emission mask",
                value=judged["levelDbm"] if judged else None,
                limit=judged["limitDbmPerMHz"] if judged else None,
                margin=judged["margin"] if judged else None,
                passed=None,
                cite=_cfr(lim, m["cite"]),
                unit="dBm",
                sense="max",
                na=True,
                note=(
                    "Not evaluated: no failure in the judged part. "
                    if judged
                    else "Not evaluated. "
                )
                + widen,
                detail=mask_detail,
            )
        )

    # ACLR (EUD judged) and PAPR (CBSD judged)
    adj_lo = channel_power(f, a, rbw, lo - bw, lo)
    adj_hi = channel_power(f, a, rbw, hi, hi + bw)
    aclr = pow_ch - max(adj_lo, adj_hi)
    aclr_detail = {"key": "aclr", "adjLowDbm": adj_lo, "adjHighDbm": adj_hi}
    aclr_cite = _cfr(lim, m["cite"])
    if not cbsd:
        if f0 <= lo - bw and f1 >= hi + bw:
            checks.append(
                Check.at_least("ACLR", aclr, m["eudAclrDb"], aclr_cite, "dB", detail=aclr_detail)
            )
        else:
            checks.append(
                Check.info(
                    "ACLR",
                    aclr,
                    aclr_cite,
                    "dB",
                    na=True,
                    note="Not evaluated: widen the span to "
                    f"{min(f0, lo - bw):.3f}–{max(f1, hi + bw):.3f} MHz "
                    "to cover both adjacent channels.",
                    detail=aclr_detail,
                )
            )
    else:
        checks.append(Check.info("ACLR", aclr, "Reported only (CBSD)", "dB", detail=aclr_detail))

    papr_detail = {"key": "papr"}
    papr_cite = _cfr(lim, sec["citePapr"])
    if not cbsd:
        if cfg.papr_db is not None:  # not judged for EUDs; reported when given
            checks.append(
                Check.info("PAPR", cfg.papr_db, "Reported only (EUD)", "dB", detail=papr_detail)
            )
    elif cfg.papr_db is None:
        checks.append(
            Check.info(
                "PAPR",
                None,
                papr_cite,
                "dB",
                note="PAPR not measured: pass --papr <dB>.",
                detail=papr_detail,
            )
        )
    else:
        checks.append(
            Check.at_most("PAPR", cfg.papr_db, sec["paprDb"], papr_cite, "dB", detail=papr_detail)
        )

    ob = obw(f, a, OBW_FRAC)
    checks.append(
        Check.info(
            "99% OBW",
            ob.bw_hz,
            "Reported only",
            "Hz",
            detail={"key": "obw", "oLMHz": ob.o_l, "oRMHz": ob.o_r},
        )
    )
    checks.append(
        Check.info(
            f"{meas.ebwNDb:g} dB EBW",
            ebw.bw_hz,
            "Reported only",
            "Hz",
            detail={"key": "ebw", "m1MHz": ebw.f_l, "m2MHz": ebw.f_r},
        )
    )
    return Result(tech="cbrs", checks=checks)
