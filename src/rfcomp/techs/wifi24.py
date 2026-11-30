"""Wi-Fi 2.4 GHz DTS checks (§15.247, §15.205).

Port of legacy/rf-lab/tools/wifi-24 (status `review`). Trace measurements are checked against the
golden cases in tests/golden/wifi24/. Departures from the page are listed under "Intentional
differences" in docs/MIGRATION_PLAN.md: separate dBc checks below and above the band (the page
judged 2390–2400 MHz only), no PASS on a partly covered region, and a §15.215(c) containment check.
Each restricted band is judged for both §15.35(b) detectors (average −41.23 and peak −21.23 dBm/MHz
EIRP): `detector` names the main trace's detector, and an optional second trace supplies the other.
"""

from __future__ import annotations

import math
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict

from rfcomp.core.measure import channel_power, max_in_range, n_db_bandwidth, obw
from rfcomp.core.result import Check, Result
from rfcomp.core.trace import Trace
from rfcomp.core.units import field_dbuv_to_eirp, scale_to_bw
from rfcomp.limits import Limits, load
from rfcomp.techs._regions import (
    RestrictedSource,
    dbc_check,
    restricted_checks,
    widen_note,
)

SECTION = "wifi24"
OBW_FRAC = 0.99
OBW_CITE = "ISED RSS-Gen (reported only)"
POWER_LABEL = "Channel power (est.)"
CLIPPED_NOTE = "Widen the span: the trace does not fall n dB at the edge."


class Wifi24Config(BaseModel):
    """Analysis settings. Limits are not configurable here; they come from wifi24.yaml."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    antenna_gain_dbi: float  # required: converts the conducted trace to EIRP and sets the reduction
    band_edge_method: Literal["peak", "average"] = "peak"
    detector: Literal["peak", "average"] = "average"  # trace detector: sets the restricted limit
    rbw_hz: float | None = None  # overrides trace.rbw


def _rules(lim: Limits) -> tuple[dict, dict, dict]:
    sec = lim.fcc[SECTION]
    return sec, sec["dts"], lim.function("wifi24Checks")


def cfr(lim: Limits, *paras: str) -> str:
    """'47 CFR §a, §b' using the title prefix of the section cite ('47 CFR §15.247')."""
    title = lim.fcc[SECTION]["cite"].split("§")[0].strip()
    return f"{title} {', '.join(paras)}".strip()


def gain_excess_db(antenna_gain_dbi: float, limits: Limits | None = None) -> float:
    """dB by which power and PSD limits drop: (gain − 6 dBi) × 1, never negative (§15.247(b)(4))."""
    lim = limits or load()
    _, dts, rules = _rules(lim)
    return max(0.0, antenna_gain_dbi - dts["antennaGainRefDbi"]) * rules["gainReductionDbPerDb"]


def restricted_eirp_dbm_per_mhz(
    limits: Limits | None = None, detector: Literal["peak", "average"] = "average"
) -> float:
    """§15.209(a) limit above 960 MHz at 3 m as EIRP per MHz: average ≈ −41.23 dBm, or the
    §15.35(b) peak limit ≈ −21.23 dBm."""
    g = (limits or load()).fcc["generalLimits15209"]
    key = "peakDbuvPerM" if detector == "peak" else "avgDbuvPerM"
    return field_dbuv_to_eirp(g["above960MHz"][key], g["distanceM"])


def restricted_sources(
    trace: Trace,
    rbw: float,
    gain: float,
    ref_hz: float,
    detector: str,
    average_trace: Trace | None,
    peak_trace: Trace | None,
) -> dict[str, RestrictedSource]:
    """Traces per detector for the restricted bands: the main one, plus the other detector's."""
    other = {"average": peak_trace, "peak": average_trace}
    same = {"average": average_trace, "peak": peak_trace}[detector]
    if same is not None:
        raise ValueError(f"the main trace is already the {detector}-detector trace")
    srcs = {detector: _source(trace.f, trace.a, rbw, gain, ref_hz, "main")}
    o = other[detector]
    if o is not None:
        o_det = "peak" if detector == "average" else "average"
        if not o.rbw:
            raise ValueError(f"the {o_det}-detector trace needs an RBW")
        srcs[o_det] = _source(o.f, o.a, o.rbw, gain, ref_hz, f"{o_det}-trace")
    return srcs


def _source(f, a, rbw: float, gain: float, ref_hz: float, name: str) -> RestrictedSource:
    conv = 10 * math.log10(ref_hz / rbw)  # legacy: lvl + 10·log10(1e6 / rbw) + gain
    return RestrictedSource(
        np.asarray(f, dtype=float),
        np.asarray(a, dtype=float),
        lambda v, _f: v + conv + gain,
        rbw,
        name,
    )


def evaluate(
    trace: Trace,
    cfg: Wifi24Config,
    limits: Limits | None = None,
    average_trace: Trace | None = None,
    peak_trace: Trace | None = None,
) -> Result:
    """Run every 2.4 GHz check on a conducted analyzer trace (MHz, dBm per RBW).

    Same measurements as legacy/rf-lab/tools/wifi-24 measure(), at full precision:
      - 6 dB bandwidth (whole trace) >= 500 kHz,
      - 99% OBW (informational),
      - channel power over 2400–2483.5 MHz <= 30 dBm − gain excess,
      - peak PSD: highest in-band point scaled from RBW to 3 kHz <= 8 dBm − gain excess,
      - §15.247(d) dBc below 2400 and above 2483.5 MHz (two checks; in-band peak as reference). No
        attenuation below the §15.209 level is required, so the requirement is capped there,
      - restricted bands 2483.5–2500 and 2310–2390 MHz: level + 10·log10(1 MHz / RBW) + gain
        <= the §15.209 average and §15.35(b) peak EIRP limits (two checks per band, one per
        detector; `average_trace` / `peak_trace` give the detector the main trace lacks),
      - §15.215(c): the 20 dB bandwidth inside 2400–2483.5 MHz (intentional addition).
    """
    lim = limits or load()
    sec, dts, rules = _rules(lim)
    lo, hi = sec["band"]["loMHz"], sec["band"]["hiMHz"]
    rbw = cfg.rbw_hz if cfg.rbw_hz is not None else trace.rbw
    if not rbw:
        raise ValueError("trace RBW is required (set trace.rbw or cfg.rbw_hz)")
    f, a = trace.f, trace.a
    gain = cfg.antenna_gain_dbi
    excess = gain_excess_db(gain, lim)
    gain_cites = [rules["citeGain"]] if excess > 0 else []

    # --- bandwidths -------------------------------------------------------------------------------
    n6 = lim.dts_bandwidth.nDb
    bw = n_db_bandwidth(f, a, n6)
    bw_check = Check.at_least(
        label=f"{n6:g} dB bandwidth",
        value=bw.bw_hz,
        limit=dts["min6dBBwKHz"] * 1e3,
        cite=cfr(lim, rules["cite6dB"]),
        unit="Hz",
        note=CLIPPED_NOTE if bw.clipped else None,
        detail={
            "key": "bandwidth",
            "m1MHz": bw.f_l,
            "m2MHz": bw.f_r,
            "nDb": n6,
            "peakDbm": bw.pk,
            "peakMHz": float(f[bw.pi]),
            "clipped": bw.clipped,
        },
    )
    ob = obw(f, a, OBW_FRAC)
    obw_check = Check.info(
        "99% OBW",
        ob.bw_hz,
        OBW_CITE,
        "Hz",
        detail={"key": "obw", "oLMHz": ob.o_l, "oRMHz": ob.o_r, "frac": OBW_FRAC},
    )

    # --- §15.215(c) containment -------------------------------------------------------------------
    bc = rules["bwContainment"]
    b20 = n_db_bandwidth(f, a, bc["nDb"])
    bc_detail: dict[str, float | bool | str | None] = {
        "key": "bw_containment",
        "m1MHz": b20.f_l,
        "m2MHz": b20.f_r,
        "nDb": bc["nDb"],
        "loMHz": lo,
        "hiMHz": hi,
        "clipped": b20.clipped,
        "description": f"{bc['nDb']:g} dB bandwidth within {lo:g}–{hi:g} MHz",
    }
    bc_label = f"{bc['nDb']:g} dB BW in band"
    if b20.clipped:
        containment = Check.info(
            bc_label,
            None,
            cfr(lim, bc["cite"]),
            "kHz",
            review=bc["review"],
            note=f"Widen the span: {bc['nDb']:g} dB points not found",
            detail=bc_detail,
        )
    else:
        margin_khz = min(b20.f_l - lo, hi - b20.f_r) * 1e3
        containment = Check(
            label=bc_label,
            value=margin_khz,
            limit=0.0,
            margin=margin_khz,
            passed=b20.f_l >= lo and b20.f_r <= hi,
            cite=cfr(lim, bc["cite"]),
            unit="kHz",
            sense="min",
            review=bc["review"],
            detail=bc_detail,
        )

    # --- conducted power --------------------------------------------------------------------------
    pow_dbm = channel_power(f, a, rbw, lo, hi)
    pow_lim = dts["maxConductedDbm"] - excess
    pow_detail = {
        "key": "power",
        "antennaGainDbi": gain,
        "gainExcessDb": excess,
        "loMHz": lo,
        "hiMHz": hi,
    }
    power_cite = cfr(lim, rules["citePower"], *gain_cites)
    span_short = bw.clipped or b20.clipped
    if span_short and pow_dbm <= pow_lim:
        power = Check.info(
            POWER_LABEL,
            None,
            power_cite,
            "dBm",
            note="Widen the span: the signal is not fully inside the trace "
            f"(measured {pow_dbm:.2f} dBm is a lower bound).",
            detail={**pow_detail, "measuredDbm": pow_dbm, "limitDbm": pow_lim},
        )
    else:
        power = Check.at_most(
            label=POWER_LABEL,
            value=pow_dbm,
            limit=pow_lim,
            cite=power_cite,
            unit="dBm",
            note="Partial span: power is a lower bound and already over the limit."
            if span_short
            else None,
            detail=pow_detail,
        )

    # --- PSD --------------------------------------------------------------------------------------
    in_band = max_in_range(f, a, lo, hi)
    psd_lim = dts["psdDbmPer3kHz"] - excess
    psd_cite = cfr(lim, rules["citePsd"], *gain_cites)
    ref_hz = rules["psdRefHz"]
    if in_band is None:
        psd_check = Check.info(
            "Peak PSD",
            None,
            psd_cite,
            "dBm/3kHz",
            note=widen_note(lo, hi),
            detail={"key": "psd", "rbwHz": rbw, "refHz": ref_hz},
        )
    else:
        psd_check = Check.at_most(
            label="Peak PSD",
            value=scale_to_bw(in_band.max, rbw, ref_hz),
            limit=psd_lim,
            cite=psd_cite,
            unit="dBm/3kHz",
            detail={
                "key": "psd",
                "peakDbm": in_band.max,
                "peakMHz": in_band.at,
                "rbwHz": rbw,
                "refHz": ref_hz,
            },
        )

    # --- conversion to EIRP per MHz (restricted bands, and the §15.247(d) floor) -----------------
    floor_lim = restricted_eirp_dbm_per_mhz(lim)  # §15.247(d) floor: always the average limit
    ref_bw = rules["restrictedRefHz"]
    conv_db = 10 * math.log10(ref_bw / rbw)

    # the §15.209 level in trace units (conducted dBm per RBW)
    floor_trace = floor_lim - conv_db - gain

    # --- §15.247(d) band edges (dBc) --------------------------------------------------------------
    req = dts["bandEdgeDbc"]["peakMethod" if cfg.band_edge_method == "peak" else "averageMethod"]
    ref_dbm = in_band.max if in_band is not None else bw.pk
    be_cite = cfr(lim, rules["citeBandEdge"])
    edge = rules["bandEdgeRefHz"] / 1e6
    rb, ra = sec["restrictedBelow"], sec["restrictedAbove"]
    win = max_in_range(f, a, rb["hiMHz"], lo)  # the page's 2390–2400 MHz window
    be_low = dbc_check(
        key="band_edge_low",
        label=f"Band edge < {lo:g} MHz ({cfg.band_edge_method})",
        f=f,
        a=a,
        in_region=lambda x: x <= lo,
        ref_dbm=ref_dbm,
        required_dbc=req,
        need_lo=lo - edge,
        need_hi=lo,
        cite=be_cite,
        floor_dbm=floor_trace,
        detail={
            "method": cfg.band_edge_method,
            "edgeMHz": lo,
            "windowDbc": None if win is None else ref_dbm - win.max,
        },
    )
    be_high = dbc_check(
        key="band_edge_high",
        label=f"Band edge > {hi:g} MHz ({cfg.band_edge_method})",
        f=f,
        a=a,
        in_region=lambda x: x >= hi,
        ref_dbm=ref_dbm,
        required_dbc=req,
        need_lo=hi,
        need_hi=hi + edge,
        cite=be_cite,
        floor_dbm=floor_trace,
        detail={"method": cfg.band_edge_method, "edgeMHz": hi},
    )

    # --- restricted bands (EIRP), both detectors ------------------------------------------------
    srcs = restricted_sources(trace, rbw, gain, ref_bw, cfg.detector, average_trace, peak_trace)
    r_lims = {d: restricted_eirp_dbm_per_mhz(lim, d) for d in ("average", "peak")}
    r_cites = {
        "average": cfr(lim, rules["citeRestricted"]),
        "peak": cfr(lim, rules["citeRestrictedPeak"]),
    }

    def restricted(key: str, band: dict) -> list[Check]:
        r_lo, r_hi = band["loMHz"], band["hiMHz"]
        return restricted_checks(
            key=key,
            lo=r_lo,
            hi=r_hi,
            traces=srcs,
            in_region=lambda x: r_lo <= x <= r_hi,
            limits=r_lims,
            cites=r_cites,
            detail={"antennaGainDbi": gain, "refHz": ref_bw, "mainDetector": cfg.detector},
        )

    return Result(
        tech="wifi24",
        checks=[
            bw_check,
            obw_check,
            power,
            psd_check,
            be_low,
            be_high,
            *restricted("restricted_high", ra),
            *restricted("restricted_low", rb),
            containment,
        ],
    )
