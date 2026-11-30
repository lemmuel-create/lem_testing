"""LTE device-side checks: Bands 2, 4, 5, 12, 13, 66, 71 (47 CFR Parts 22, 24, 27).

Port of legacy/rf-lab/tools/lte-mask (status `review`); values are checked against the golden
cases in tests/golden/lte/. Intentional differences from the page (docs/MIGRATION_PLAN.md):
  - channel containment in the band's uplink range is a new check;
  - device class (mobile / portable / fixed) is required; mobile stations in Bands 12/13 get
    30 W ERP, and fixed-station power is N/A where the rule sets no judgeable uplink limit;
  - Band 13's public-safety limit (763–775 / 793–805 MHz) is its own check (−35 dBm, or −46 dBm
    for fixed stations); the −13 dBm mask is also judged in those ranges;
  - both masks judge only fully covered windows (the page scales partial windows at the trace
    ends) and are N/A, never PASS, until the trace covers every mask segment;
  - PAPR is an input (`papr_db`); without one a PCS/AWS PAPR check is N/A;
  - Band 13's §27.53(f) GNSS limits (1559–1610 MHz, wideband and discrete) are two new checks,
    judged on a second trace (`gnss_trace`) or the main one, N/A until a trace covers the range.
Cable loss goes in the trace offset; `antenna_gain_dbi` is the antenna gain alone.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from pydantic import BaseModel, ConfigDict, model_validator

from rfcomp.core.measure import WindowPower, channel_power, n_db_bandwidth, obw
from rfcomp.core.result import Check, Result
from rfcomp.core.trace import Trace
from rfcomp.core.units import DBW_TO_DBM_DB
from rfcomp.limits import Limits, LteClassOverride, load

SECTION = "lte"
OBW_FRAC = 0.99


class LteConfig(BaseModel):
    """Analysis settings. Limits come from lte.yaml; cable loss goes in the trace offset."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    band: str  # key of sections.lte.bands, e.g. "B66"
    bw_mhz: float
    device_class: str  # one of functions.lteDeviceClass.classes
    antenna_gain_dbi: float
    low_mhz: float | None = None  # lower channel edge
    center_mhz: float | None = None  # or the channel centre
    papr_db: float | None = None  # measured PAPR at 0.1 % CCDF
    rbw_hz: float | None = None  # overrides trace.rbw
    gnss_antenna_gain_dbi: float | None = None  # antenna gain in 1559–1610 MHz (Band 13 GNSS)
    gnss_rbw_hz: float | None = None  # overrides gnss_trace.rbw

    @model_validator(mode="after")
    def _one_position(self) -> LteConfig:
        if (self.low_mhz is None) == (self.center_mhz is None):
            raise ValueError("give exactly one of low_mhz or center_mhz")
        return self

    def edges(self) -> tuple[float, float]:
        if self.low_mhz is not None:
            return self.low_mhz, self.low_mhz + self.bw_mhz
        assert self.center_mhz is not None
        return self.center_mhz - self.bw_mhz / 2, self.center_mhz + self.bw_mhz / 2


def bands(limits: Limits | None = None) -> dict[str, dict]:
    return (limits or load()).fcc[SECTION]["bands"]


def device_classes(limits: Limits | None = None) -> list[str]:
    return list((limits or load()).lte_device_class.classes)


def class_override(
    band: str, device_class: str, hi_mhz: float, limits: Limits | None = None
) -> LteClassOverride | None:
    """The override for this band and class, if one applies to a channel ending at hi_mhz."""
    o = (limits or load()).lte_device_class.overrides.get(band, {}).get(device_class)
    if o is None or (o.aboveMHz is not None and hi_mhz <= o.aboveMHz):
        return None
    return o


@dataclass(frozen=True)
class MaskPlan:
    """Mask geometry for one channel: windows (Hz), near-edge width (MHz), required span."""

    near_hz: float
    far_hz: float
    near_width_mhz: float
    ebw_hz: float
    required_lo: float
    required_hi: float


def mask_required_span(
    lo: float, hi: float, near_width_mhz: float, far_hz: float
) -> tuple[float, float]:
    """Trace span needed to judge every −13 dBm mask segment: one window past the near-edge zone."""
    return lo - near_width_mhz - far_hz / 1e6, hi + near_width_mhz + far_hz / 1e6


def extra_required_span(extra: list[dict]) -> tuple[float, float]:
    """Trace span needed to judge every extra-mask range: one window past each end."""
    return (
        min(e["loMHz"] - e["bwHz"] / 1e6 for e in extra),
        max(e["hiMHz"] + e["bwHz"] / 1e6 for e in extra),
    )


def _cfr(*paras: str) -> str:
    return f"47 CFR {', '.join(paras)}"


def _worst(
    margins: np.ndarray, sel: np.ndarray, f: np.ndarray, idx: np.ndarray, lvl, lims, mbws, segs
) -> dict | None:
    if not sel.any():
        return None
    k = int(np.flatnonzero(sel)[int(np.argmin(margins[sel]))])
    return {
        "margin": float(margins[k]),
        "atMHz": float(f[idx[k]]),
        "levelDbm": float(lvl[k]),
        "limitDbm": float(lims[k]),
        "windowHz": float(mbws[k]),
        "segment": segs[k],
    }


def _levels(win: WindowPower, idx: np.ndarray, mbws: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    lvl = np.empty(len(idx))
    full = np.zeros(len(idx), dtype=bool)
    for w in np.unique(mbws):
        sel = mbws == w
        lvl[sel], full[sel] = win.level(idx[sel], float(w))
    return lvl, full


def _fmt_hz(h: float) -> str:
    return f"{h / 1e6:g} MHz" if h >= 1e6 else f"{h / 1e3:g} kHz"


def gnss_applies(band: str, limits: Limits | None = None) -> bool:
    """True when the band carries the §27.53(f) GNSS limits (functions.lteGnss.bands)."""
    return band in (limits or load()).function("lteGnss")["bands"]


def evaluate(
    trace: Trace,
    cfg: LteConfig,
    limits: Limits | None = None,
    gnss_trace: Trace | None = None,
) -> Result:
    """Run every LTE check on an analyzer trace (MHz, conducted dBm per RBW, offset applied).

    `gnss_trace` is an optional second trace (offset applied) covering 1559–1610 MHz for Band 13's
    §27.53(f) checks; without it those checks use the main trace.
    """
    lim = limits or load()
    sec = lim.fcc[SECTION]
    dc, lm = lim.lte_device_class, lim.lte_measurement
    if cfg.band not in sec["bands"]:
        raise ValueError(f"band {cfg.band!r} is not one of {list(sec['bands'])}")
    if cfg.device_class not in dc.classes:
        raise ValueError(f"device class {cfg.device_class!r} is not one of {dc.classes}")
    b = sec["bands"][cfg.band]
    if cfg.bw_mhz not in b["bwsMHz"]:
        raise ValueError(f"{cfg.band}: bandwidth {cfg.bw_mhz:g} MHz is not one of {b['bwsMHz']}")
    rbw = cfg.rbw_hz if cfg.rbw_hz is not None else trace.rbw
    if not rbw:
        raise ValueError("trace RBW is required (set trace.rbw or cfg.rbw_hz)")
    f, a = np.asarray(trace.f, dtype=float), np.asarray(trace.a, dtype=float)
    lo, hi = cfg.edges()
    f0, f1 = float(f[0]), float(f[-1])
    part_cite = f"47 CFR Part {b['part']}"
    checks: list[Check] = []
    common = {"band": cfg.band, "deviceClass": cfg.device_class, "bwMHz": cfg.bw_mhz}

    # channel inside the uplink band (intentional addition)
    ul_lo, ul_hi = b["ulLoMHz"], b["ulHiMHz"]
    clear = min(lo - ul_lo, ul_hi - hi)
    checks.append(
        Check(
            label=f"Channel in {cfg.band} uplink",
            value=clear,
            limit=0.0,
            margin=clear,
            passed=lo >= ul_lo and hi <= ul_hi,
            cite=part_cite,
            unit="MHz",
            sense="min",
            detail={
                "key": "channel",
                "loMHz": lo,
                "hiMHz": hi,
                "bandLoMHz": ul_lo,
                "bandHiMHz": ul_hi,
                **common,
            },
        )
    )

    # radiated power (ERP below 1 GHz, EIRP above, as the band's rule states)
    pow_ch = channel_power(f, a, rbw, lo, hi)
    eirp = pow_ch + cfg.antenna_gain_dbi
    erp = eirp - sec["erpOffsetDb"]
    erp_band = b["limitType"] == "ERP"
    rad = erp if erp_band else eirp
    kind = b["limitType"]
    p_detail = {
        "key": "power",
        "conductedDbm": pow_ch,
        "eirpDbm": eirp,
        "erpDbm": erp,
        "limitType": kind,
        "gainDbi": cfg.antenna_gain_dbi,
        "rbwHz": rbw,
        **common,
    }
    ov = class_override(cfg.band, cfg.device_class, hi, lim)
    if ov is not None and ov.limitDbm is None:
        checks.append(
            Check.info(
                kind,
                rad,
                _cfr(ov.cite),
                "dBm",
                na=True,
                review=dc.review,
                note=f"Not evaluated ({cfg.device_class}): {ov.note}",
                detail=p_detail,
            )
        )
    elif ov is not None:
        assert ov.limitDbm is not None
        checks.append(
            Check.at_most(
                kind, rad, ov.limitDbm, _cfr(ov.cite), "dBm", review=dc.review, detail=p_detail
            )
        )
    else:
        checks.append(
            Check.at_most(kind, rad, b["limitDbm"], _cfr(b["citePower"]), "dBm", detail=p_detail)
        )

    # emission masks
    win = WindowPower(f, a, rbw)
    ebw = n_db_bandwidth(f, a, lm.ebwNDb)
    ne = b["nearEdge"]
    frac = ne.get("rbwFracOfEbw")
    near_hz = max(frac * ebw.bw_hz, lm.nearEdgeMinRbwHz) if frac else ne["minRbwHz"]
    near_w = ne["widthHz"] / 1e6
    far_hz = b["maskBwHz"]
    abs_dbm = sec["mask"]["absDbm"]
    extra = b.get("extraMasks") or []
    extra_dbm = ov.extraMaskDbm if ov is not None and ov.extraMaskDbm is not None else None

    out = np.flatnonzero((f < lo) | (f > hi))
    d = np.where(f[out] < lo, lo - f[out], f[out] - hi)
    in_extra = np.full(len(out), -1)
    for j, e in enumerate(extra):
        in_extra[(in_extra < 0) & (f[out] >= e["loMHz"]) & (f[out] <= e["hiMHz"])] = j

    # −13 dBm mask, every out-of-block point (rule: §27.53(c)(1)–(2) also apply in Band 13's
    # public-safety ranges)
    g_mbw = np.where(d <= near_w, near_hz, float(far_hz))
    g_ok = d * 1e6 >= g_mbw / 2
    g_idx, g_mbw, g_d = out[g_ok], g_mbw[g_ok], d[g_ok]
    g_lvl, g_full = _levels(win, g_idx, g_mbw)
    g_lims = np.full(len(g_idx), float(abs_dbm))
    g_marg = g_lims - g_lvl
    g_segs = [
        f"{abs_dbm:g} dBm in {_fmt_hz(w)} {'within' if dd <= near_w else 'beyond'} "
        f"{_fmt_hz(ne['widthHz'])} of the {'lower' if ff < lo else 'upper'} edge"
        for w, dd, ff in zip(g_mbw, g_d, f[g_idx], strict=True)
    ]
    need_lo, need_hi = mask_required_span(lo, hi, near_w, far_hz)
    covered = f0 <= need_lo and f1 >= need_hi
    judged = _worst(g_marg, g_full, f, g_idx, g_lvl, g_lims, g_mbw, g_segs)

    # the page's combined mask result (public-safety points judged only at −35 dBm in 6.25 kHz;
    # partial windows scaled) — kept for golden comparison
    l_mbw = np.where(
        in_extra >= 0,
        np.array([extra[j]["bwHz"] if j >= 0 else 0.0 for j in in_extra]),
        np.where(d <= near_w, near_hz, float(far_hz)),
    )
    l_lims = np.where(
        in_extra >= 0,
        np.array([extra[j]["dbm"] if j >= 0 else 0.0 for j in in_extra]),
        float(abs_dbm),
    )
    l_ok = d * 1e6 >= l_mbw / 2
    l_idx, l_mbw, l_lims = out[l_ok], l_mbw[l_ok], l_lims[l_ok]
    l_lvl, _ = _levels(win, l_idx, l_mbw)
    legacy = _worst(
        l_lims - l_lvl,
        np.ones(len(l_idx), dtype=bool),
        f,
        l_idx,
        l_lvl,
        l_lims,
        l_mbw,
        ["legacy"] * len(l_idx),
    )

    mask_detail = {
        "key": "mask",
        "nearWindowHz": near_hz,
        "nearEbwFrac": frac or None,
        "nearMinRbwHz": lm.nearEdgeMinRbwHz if frac else None,
        "farWindowHz": far_hz,
        "limitDbm": abs_dbm,
        "limitInWindow": True,
        "nearWidthMHz": near_w,
        "ebwHz": ebw.bw_hz,
        "requiredLoMHz": need_lo,
        "requiredHiMHz": need_hi,
        "covered": covered,
        "judgedPoints": int(g_full.sum()),
        "legacy": legacy,
        **common,
    }
    mask_cite = _cfr(b["citeMask"])
    near_review = bool(frac) and near_hz == lm.nearEdgeMinRbwHz and lm.review
    checks.append(
        _mask_check(
            f"Emission mask ({abs_dbm:g} dBm)",
            judged,
            covered,
            mask_detail,
            mask_cite,
            f0,
            f1,
            need_lo,
            need_hi,
            review=near_review,
        )
    )

    if extra:
        e_idx_all = out[in_extra >= 0]
        e_j = in_extra[in_extra >= 0]
        e_d = d[in_extra >= 0]
        e_mbw = np.array([extra[j]["bwHz"] for j in e_j], dtype=float)
        e_ok = e_d * 1e6 >= e_mbw / 2
        e_idx, e_mbw, e_j = e_idx_all[e_ok], e_mbw[e_ok], e_j[e_ok]
        e_lims = np.array(
            [extra_dbm if extra_dbm is not None else extra[j]["dbm"] for j in e_j], dtype=float
        )
        e_lvl, e_full = _levels(win, e_idx, e_mbw)
        e_segs = [
            f"{e_lims[k]:g} dBm in {_fmt_hz(e_mbw[k])}, "
            f"{extra[e_j[k]]['loMHz']:g}–{extra[e_j[k]]['hiMHz']:g} MHz"
            for k in range(len(e_idx))
        ]
        e_judged = _worst(e_lims - e_lvl, e_full, f, e_idx, e_lvl, e_lims, e_mbw, e_segs)
        x_lo, x_hi = extra_required_span(extra)
        x_cov = f0 <= x_lo and f1 >= x_hi
        x_cite = (
            _cfr(ov.extraMaskCite)
            if extra_dbm is not None and ov and ov.extraMaskCite
            else _cfr(extra[0]["cite"])
        )
        checks.append(
            _mask_check(
                "Public-safety mask",
                e_judged,
                x_cov,
                {
                    "key": "mask_ps",
                    "limitInWindow": True,
                    "requiredLoMHz": x_lo,
                    "requiredHiMHz": x_hi,
                    "covered": x_cov,
                    "judgedPoints": int(e_full.sum()),
                    "limitDbm": extra_dbm if extra_dbm is not None else extra[0]["dbm"],
                    "ranges": [
                        {
                            "loMHz": e["loMHz"],
                            "hiMHz": e["hiMHz"],
                            "windowHz": e["bwHz"],
                            "limitDbm": extra_dbm if extra_dbm is not None else e["dbm"],
                        }
                        for e in extra
                    ],
                    **common,
                },
                x_cite,
                f0,
                f1,
                x_lo,
                x_hi,
                review=extra_dbm is not None and dc.review,
            )
        )

    if gnss_applies(cfg.band, lim):
        checks += _gnss_checks(lim, cfg, gnss_trace or trace, gnss_trace is not None, rbw)
    elif gnss_trace is not None:
        raise ValueError(f"{cfg.band}: no GNSS limit applies; a GNSS trace is only for Band 13")

    # PAPR (an input: never measured from the trace)
    papr_detail = {"key": "papr"}
    if b.get("paprDb") is not None:
        papr_cite = _cfr(b["citePapr"])
        if cfg.papr_db is None:
            checks.append(
                Check.info(
                    "PAPR",
                    None,
                    papr_cite,
                    "dB",
                    na=True,
                    note="Not evaluated: PAPR not measured; pass --papr <dB>.",
                    detail=papr_detail,
                )
            )
        else:
            checks.append(
                Check.at_most("PAPR", cfg.papr_db, b["paprDb"], papr_cite, "dB", detail=papr_detail)
            )
    elif cfg.papr_db is not None:
        checks.append(
            Check.info(
                "PAPR",
                cfg.papr_db,
                f"Reported only (no PAPR limit in {cfg.band})",
                "dB",
                detail=papr_detail,
            )
        )

    checks.append(
        Check.info(
            "Conducted power",
            pow_ch,
            "Reported only",
            "dBm",
            detail={"key": "conducted", "loMHz": lo, "hiMHz": hi},
        )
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
            f"{lm.ebwNDb:g} dB EBW",
            ebw.bw_hz,
            "Reported only",
            "Hz",
            detail={"key": "ebw", "m1MHz": ebw.f_l, "m2MHz": ebw.f_r},
        )
    )
    return Result(tech="lte", checks=checks)


def _gnss_checks(
    lim: Limits, cfg: LteConfig, t: Trace, separate: bool, main_rbw: float
) -> list[Check]:
    """§27.53(f): wideband EIRP per MHz and discrete EIRP in 1559–1610 MHz (two checks)."""
    g = lim.function("lteGnss")
    lo, hi = float(g["loMHz"]), float(g["hiMHz"])
    w_hz = float(g["widebandWindowHz"])
    wb_lim = g["widebandDbwPerMHz"] + DBW_TO_DBM_DB
    d_lim = g["discreteDbw"] + DBW_TO_DBM_DB
    cite = _cfr(g["cite"])
    if separate:
        rbw = cfg.gnss_rbw_hz if cfg.gnss_rbw_hz is not None else t.rbw
        if not rbw:
            raise ValueError("GNSS trace RBW is required (set gnss_trace.rbw or cfg.gnss_rbw_hz)")
    else:
        rbw = main_rbw
    f, a = np.asarray(t.f, dtype=float), np.asarray(t.a, dtype=float)
    f0, f1 = float(f[0]), float(f[-1])
    common = {
        "band": cfg.band,
        "loMHz": lo,
        "hiMHz": hi,
        "rbwHz": rbw,
        "gnssTrace": "separate" if separate else "main",
        "gainDbi": cfg.gnss_antenna_gain_dbi,
    }
    wb_label, d_label = "GNSS wideband (EIRP)", "GNSS discrete (EIRP)"
    if cfg.gnss_antenna_gain_dbi is None:
        if f0 <= lo and f1 >= hi:
            note = (
                "Not evaluated: antenna gain in 1559–1610 MHz not given; pass --gnss-antenna-gain."
            )
        else:
            note = (
                f"Not evaluated: the trace ({f0:.3f}–{f1:.3f} MHz) does not cover "
                f"{lo:g}–{hi:g} MHz and no antenna gain there is given; "
                "pass --gnss-trace and --gnss-antenna-gain."
            )
        return [
            Check.info(
                lbl,
                None,
                cite,
                unit,
                na=True,
                review=g["review"],
                note=note,
                detail={"key": key, **common},
            )
            for lbl, unit, key in (
                (wb_label, "dBm/MHz", "gnss_wideband"),
                (d_label, "dBm", "gnss_discrete"),
            )
        ]
    gain = cfg.gnss_antenna_gain_dbi
    idx = np.flatnonzero((f >= lo) & (f <= hi))

    # wideband: power in a 1 MHz window centred on each in-range point, full windows only
    wb_judged = None
    wb_full = np.zeros(0, dtype=bool)
    if len(idx) and len(f) > 1:
        lvl, wb_full = WindowPower(f, a, rbw).level(idx, w_hz)
        eirp = lvl + gain
        lims = np.full(len(idx), float(wb_lim))
        segs = [f"{wb_lim:g} dBm/MHz EIRP ({g['widebandDbwPerMHz']:g} dBW/MHz)"] * len(idx)
        wb_judged = _worst(lims - eirp, wb_full, f, idx, eirp, lims, np.full(len(idx), w_hz), segs)
    need_lo, need_hi = lo - w_hz / 2e6, hi + w_hz / 2e6
    wb_cov = f0 <= need_lo and f1 >= need_hi
    wb = _mask_check(
        wb_label,
        wb_judged,
        wb_cov,
        {
            "key": "gnss_wideband",
            "windowHz": w_hz,
            "limitDbm": wb_lim,
            "requiredLoMHz": need_lo,
            "requiredHiMHz": need_hi,
            "covered": wb_cov,
            "judgedPoints": int(wb_full.sum()),
            **common,
        },
        cite,
        f0,
        f1,
        need_lo,
        need_hi,
        review=g["review"],
        unit="dBm/MHz",
    )

    # discrete: highest point (one RBW) as EIRP; an RBW wider than 700 Hz overstates it
    d_judged = None
    if len(idx):
        k = int(idx[int(np.argmax(a[idx]))])
        lvl_d = float(a[k]) + gain
        d_judged = {
            "margin": d_lim - lvl_d,
            "atMHz": float(f[k]),
            "levelDbm": lvl_d,
            "limitDbm": float(d_lim),
            "windowHz": rbw,
            "segment": f"{d_lim:g} dBm EIRP ({g['discreteDbw']:g} dBW), highest point in "
            f"{_fmt_hz(rbw)} RBW",
        }
    d_cov = f0 <= lo and f1 >= hi
    d = _mask_check(
        d_label,
        d_judged,
        d_cov,
        {
            "key": "gnss_discrete",
            "limitDbm": d_lim,
            "requiredLoMHz": lo,
            "requiredHiMHz": hi,
            "covered": d_cov,
            "maxDiscreteBwHz": g["discreteMaxBwHz"],
            **common,
        },
        cite,
        f0,
        f1,
        lo,
        hi,
        review=g["review"],
    )
    if rbw > g["discreteMaxBwHz"] and d.value is not None:
        extra = (
            f"RBW {_fmt_hz(rbw)} is wider than {g['discreteMaxBwHz']:g} Hz: the reading includes "
            "everything in one RBW, so it overstates a discrete emission (conservative)."
        )
        d = d.model_copy(update={"note": f"{d.note}. {extra}" if d.note else extra})
    return [wb, d]


def _mask_check(
    label: str,
    judged: dict | None,
    covered: bool,
    detail: dict,
    cite: str,
    f0: float,
    f1: float,
    need_lo: float,
    need_hi: float,
    review: bool = False,
    unit: str = "dBm",
) -> Check:
    """PASS/FAIL when the trace covers every segment or a judged window fails; else N/A."""
    if judged:
        detail = {
            **detail,
            "atMHz": judged["atMHz"],
            "segment": judged["segment"],
            "windowHz": judged["windowHz"],
        }
    failed = judged is not None and judged["margin"] < 0
    widen = (
        f"Widen the span to {min(f0, need_lo):.3f}–{max(f1, need_hi):.3f} MHz "
        f"(trace {f0:.3f}–{f1:.3f} MHz); segments outside it are not judged."
    )
    base = {
        "label": label,
        "value": judged["levelDbm"] if judged else None,
        "limit": judged["limitDbm"] if judged else None,
        "margin": judged["margin"] if judged else None,
        "cite": cite,
        "unit": unit,
        "sense": "max",
        "review": review,
        "detail": detail,
    }
    if failed or covered:
        note = f"Worst at {judged['atMHz']:.3f} MHz: {judged['segment']}" if judged else None
        if failed and not covered:
            note = f"{note}. {widen}"
        return Check(passed=not failed, note=note, **base)
    lead = "Not evaluated: no failure in the judged part. " if judged else "Not evaluated. "
    return Check(passed=None, na=True, note=lead + widen, **base)
