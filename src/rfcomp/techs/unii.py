"""Wi-Fi 5 GHz U-NII checks (§15.407, §15.205): U-NII-1, 2A, 2C and 3.

Port of legacy/rf-lab/tools/wifi-unii (status `review`). Trace measurements are checked against the
golden cases in tests/golden/unii/. Departures from the page are listed under "Intentional
differences" in docs/MIGRATION_PLAN.md: separate out-of-band checks per side and per restricted band
(the page merged them into one verdict), no PASS on a partly covered region, a channel-containment
check, an outdoor-AP elevation-EIRP check from a measured input, TPC and DFS reported as information
(the page showed TPC as a failure), and an exact power comparison (the page allowed 1e-9 dB over).

U-NII-4 (5850–5895 MHz), 6 GHz and channels that straddle two sub-bands are out of scope.
"""

from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, ConfigDict

from rfcomp.core.measure import channel_power, interp, n_db_bandwidth, obw
from rfcomp.core.result import Check, Result
from rfcomp.core.trace import Trace
from rfcomp.core.units import scale_to_bw
from rfcomp.limits import Limits, load
from rfcomp.techs._regions import limit_check, restricted_checks
from rfcomp.techs.wifi24 import restricted_eirp_dbm_per_mhz, restricted_sources

SECTION = "unii"
OBW_FRAC = 0.99
OBW_CITE = "ISED RSS-Gen (reported only)"
POWER_LABEL = "Channel power (est.)"
CLIPPED_NOTE = "Widen the span: the trace does not fall n dB at the edge."
ELEVATION_NOTE = "Give --eirp-above-30deg (measured EIRP above 30° elevation)."


class UniiConfig(BaseModel):
    """Analysis settings. Limits are not configurable here; they come from unii.yaml."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    antenna_gain_dbi: float
    device_class: Literal["client", "apIndoor", "apOutdoor"]
    channel: int
    width_mhz: Literal[20, 40, 80, 160]
    eirp_above_30deg_dbm: float | None = None  # outdoor AP, U-NII-1: measured, not from the trace
    detector: Literal["peak", "average"] = "average"  # the main trace's detector
    rbw_hz: float | None = None  # overrides trace.rbw


def _sec(lim: Limits) -> dict:
    return lim.fcc[SECTION]


def cfr(lim: Limits, *paras: str) -> str:
    """'47 CFR §a, §b' using the title prefix of the section cite ('47 CFR §15.407')."""
    title = _sec(lim)["cite"].split("§")[0].strip()
    return f"{title} {', '.join(paras)}".strip()


def channel_geometry(
    channel: int, width_mhz: float, limits: Limits | None = None
) -> tuple[str, float, float, float]:
    """(sub-band key, centre, low edge, high edge) of a nominal channel, MHz.

    The sub-band is the single U-NII sub-band the channel overlaps. Raises ValueError for a channel
    that overlaps two sub-bands (straddle), none, or reaches above U-NII-3 (U-NII-4 / 6 GHz).
    """
    lim = limits or load()
    subbands = _sec(lim)["subbands"]
    fc = lim.unii_channel_center_mhz(channel)
    lo, hi = fc - width_mhz / 2, fc + width_mhz / 2
    top = max(sb["hiMHz"] for sb in subbands.values())
    if hi > top:
        raise ValueError(
            f"channel {channel} at {width_mhz:g} MHz ({lo:g}–{hi:g} MHz) extends above "
            f"{top:g} MHz; U-NII-4 and 6 GHz are out of scope"
        )
    hits = [k for k, sb in subbands.items() if lo < sb["hiMHz"] and hi > sb["loMHz"]]
    if not hits:
        raise ValueError(
            f"channel {channel} at {width_mhz:g} MHz ({lo:g}–{hi:g} MHz) is not in "
            "U-NII-1, 2A, 2C or 3"
        )
    if len(hits) > 1:
        raise ValueError(
            f"channel {channel} at {width_mhz:g} MHz ({lo:g}–{hi:g} MHz) straddles "
            f"{' and '.join(hits)}; straddling channels are out of scope"
        )
    return hits[0], fc, lo, hi


def limit_class(sb_key: str, device_class: str, limits: Limits | None = None) -> str:
    classes = _sec(limits or load())["subbands"][sb_key]["classes"]
    return device_class if device_class in classes else "any"


def power_limit_dbm(sb_key: str, cls: str, b_mhz: float, limits: Limits | None = None) -> float:
    """§15.407(a) conducted power limit before antenna-gain reduction (legacy powerLimit)."""
    lim = limits or load()
    c = _sec(lim)["subbands"][sb_key]["classes"][cls]
    if "powerFormula" in c:
        pf = lim.function("uniiChecks")["powerFormula"]
        return min(c["powerDbm"], pf["baseDbm"] + pf["perDecadeDb"] * math.log10(b_mhz))
    return c["powerDbm"]


def _band_limit(f: float, sb: dict) -> float:
    """§15.407(b) limit (dBm/MHz EIRP) at f outside the sub-band's out-of-band region."""
    olo, ohi = sb["oob"]["outsideMHz"]
    if sb["oob"]["type"] == "mask":
        return interp(sb["oob"]["points"], olo - f if f < olo else f - ohi)
    return sb["oob"]["eirpDbmPerMHz"]


def oob_band_limit_dbm_per_mhz(f: float, sb_key: str, limits: Limits | None = None) -> float | None:
    """§15.407(b) limit alone (−27 flat or the U-NII-3 mask); None inside the region."""
    sb = _sec(limits or load())["subbands"][sb_key]
    olo, ohi = sb["oob"]["outsideMHz"]
    return None if olo <= f <= ohi else _band_limit(f, sb)


def oob_limit_dbm_per_mhz(f: float, sb_key: str, limits: Limits | None = None) -> float | None:
    """The page's combined oobLimit: None inside the region, restricted level, else mask/flat."""
    lim = limits or load()
    sec = _sec(lim)
    sb = sec["subbands"][sb_key]
    olo, ohi = sb["oob"]["outsideMHz"]
    if olo <= f <= ohi:
        return None
    if any(lo <= f <= hi for lo, hi in sec["restricted"]):
        return restricted_eirp_dbm_per_mhz(lim)
    return _band_limit(f, sb)


def evaluate(
    trace: Trace,
    cfg: UniiConfig,
    limits: Limits | None = None,
    average_trace: Trace | None = None,
    peak_trace: Trace | None = None,
) -> Result:
    """Run every U-NII check on a conducted analyzer trace (MHz, dBm per RBW).

    Same measurements as legacy/rf-lab/tools/wifi-unii measure(), at full precision:
      - 26 dB emission bandwidth B (informational; feeds the U-NII-2A/2C power formula),
      - U-NII-3: 6 dB bandwidth >= 500 kHz (§15.407(e)),
      - 99% OBW (informational),
      - nominal channel inside its sub-band (intentional addition),
      - channel power over the sub-band <= §15.407(a) limit − gain excess,
      - peak PSD: whole-trace peak scaled to 1 MHz (500 kHz in U-NII-3) <= limit − gain excess,
      - §15.407(b) EIRP per MHz below and above the out-of-band region (two checks),
      - §15.205 restricted bands, two checks each (EIRP per MHz vs the §15.209 average and the
        §15.35(b) peak limit; `average_trace` / `peak_trace` give the detector the main trace
        lacks),
      - U-NII-1 outdoor AP: EIRP above 30° elevation (measured input; intentional addition),
      - TPC and DFS requirements (informational).
    """
    lim = limits or load()
    sec = _sec(lim)
    rules = lim.function("uniiChecks")
    sb_key, fc, ch_lo, ch_hi = channel_geometry(cfg.channel, cfg.width_mhz, lim)
    sb = sec["subbands"][sb_key]
    cls = limit_class(sb_key, cfg.device_class, lim)
    c = sb["classes"][cls]
    rbw = cfg.rbw_hz if cfg.rbw_hz is not None else trace.rbw
    if not rbw:
        raise ValueError("trace RBW is required (set trace.rbw or cfg.rbw_hz)")
    f, a = trace.f, trace.a
    gain = cfg.antenna_gain_dbi
    excess = max(0.0, gain - sec["antennaGainRefDbi"]) * rules["gainReductionDbPerDb"]
    gain_cites = [rules["citeGain"]] if excess > 0 else []
    geo = {"subBand": sb_key, "channel": cfg.channel, "widthMHz": cfg.width_mhz, "centerMHz": fc}

    # --- bandwidths -------------------------------------------------------------------------------
    ebw = n_db_bandwidth(f, a, rules["ebwNDb"])
    b_mhz = ebw.bw_hz / 1e6
    ebw_check = Check.info(
        f"{rules['ebwNDb']:g} dB EBW (B)",
        ebw.bw_hz,
        cfr(lim, rules["citeEbw"]) + " (reported)",
        "Hz",
        note=CLIPPED_NOTE if ebw.clipped else None,
        detail={
            "key": "ebw",
            "m1MHz": ebw.f_l,
            "m2MHz": ebw.f_r,
            "nDb": rules["ebwNDb"],
            "peakDbm": ebw.pk,
            "peakMHz": float(f[ebw.pi]),
            "clipped": ebw.clipped,
            "bMHz": b_mhz,
        },
    )
    bw6 = n_db_bandwidth(f, a, lim.dts_bandwidth.nDb)
    checks: list[Check] = [ebw_check]
    if "min6dBBwKHz" in sb:
        checks.append(
            Check.at_least(
                label=f"{bw6.n:g} dB bandwidth",
                value=bw6.bw_hz,
                limit=sb["min6dBBwKHz"] * 1e3,
                cite=cfr(lim, sb["cite6dB"]),
                unit="Hz",
                note=CLIPPED_NOTE if bw6.clipped else None,
                detail={
                    "key": "bandwidth",
                    "m1MHz": bw6.f_l,
                    "m2MHz": bw6.f_r,
                    "nDb": bw6.n,
                    "peakDbm": bw6.pk,
                    "clipped": bw6.clipped,
                },
            )
        )
    ob = obw(f, a, OBW_FRAC)
    checks.append(
        Check.info(
            "99% OBW",
            ob.bw_hz,
            OBW_CITE,
            "Hz",
            detail={"key": "obw", "oLMHz": ob.o_l, "oRMHz": ob.o_r, "frac": OBW_FRAC},
        )
    )

    # --- channel containment ----------------------------------------------------------------------
    cm = min(ch_lo - sb["loMHz"], sb["hiMHz"] - ch_hi) * 1e3
    checks.append(
        Check(
            label=f"Channel in {sb_key}",
            value=cm,
            limit=0.0,
            margin=cm,
            passed=ch_lo >= sb["loMHz"] and ch_hi <= sb["hiMHz"],
            cite=cfr(lim, sb["cite"]),
            unit="kHz",
            sense="min",
            detail={
                "key": "channel_containment",
                "loMHz": ch_lo,
                "hiMHz": ch_hi,
                "bandLoMHz": sb["loMHz"],
                "bandHiMHz": sb["hiMHz"],
                **geo,
            },
        )
    )

    # --- conducted power --------------------------------------------------------------------------
    pow_dbm = channel_power(f, a, rbw, sb["loMHz"], sb["hiMHz"])
    pow_lim = power_limit_dbm(sb_key, cls, b_mhz, lim) - excess
    uses_b = "powerFormula" in c
    power_cite = cfr(lim, sb["cite"], *gain_cites)
    pow_detail = {
        "key": "power",
        "limitClass": cls,
        "bMHz": b_mhz,
        "usesB": uses_b,
        "antennaGainDbi": gain,
        "gainExcessDb": excess,
        "loMHz": sb["loMHz"],
        "hiMHz": sb["hiMHz"],
        "subBand": sb_key,
        "channelLoMHz": ch_lo,
        "channelHiMHz": ch_hi,
    }
    if ebw.clipped and (uses_b or pow_dbm <= pow_lim):
        checks.append(
            Check.info(
                POWER_LABEL,
                None,
                power_cite,
                "dBm",
                note="Widen the span: the 26 dB points are not inside the trace "
                f"(measured {pow_dbm:.2f} dBm).",
                detail={**pow_detail, "measuredDbm": pow_dbm, "limitDbm": pow_lim},
            )
        )
    else:
        checks.append(
            Check.at_most(
                label=POWER_LABEL,
                value=pow_dbm,
                limit=pow_lim,
                cite=power_cite,
                unit="dBm",
                note="Partial span: power is a lower bound and already over the limit."
                if ebw.clipped
                else None,
                detail=pow_detail,
            )
        )

    # --- PSD --------------------------------------------------------------------------------------
    per500 = "psdDbmPer500kHz" in c
    psd_ref = 5e5 if per500 else 1e6
    psd = scale_to_bw(bw6.pk, rbw, psd_ref)
    psd_lim = (c["psdDbmPer500kHz"] if per500 else c["psdDbmPerMHz"]) - excess
    checks.append(
        Check.at_most(
            label="Peak PSD",
            value=psd,
            limit=psd_lim,
            cite=cfr(lim, sb["cite"], *gain_cites),
            unit="dBm/500kHz" if per500 else "dBm/MHz",
            detail={"key": "psd", "peakDbm": bw6.pk, "rbwHz": rbw, "refHz": psd_ref},
        )
    )

    # --- out-of-band and restricted bands (EIRP per MHz) ------------------------------------------
    olo, ohi = sb["oob"]["outsideMHz"]
    conv_db = 10 * math.log10(rules["oobRefHz"] / rbw)

    def to_eirp(v: float, _f: float) -> float:
        return v + conv_db + gain  # legacy: v + 10·log10(1e6 / rbw) + gain

    edge = rules["oobRefHz"] / 1e6
    oob_cite = cfr(lim, sb["oob"]["cite"])
    conv_detail = {"antennaGainDbi": gain, "rbwHz": rbw, "refHz": rules["oobRefHz"]}
    for key, side, region, need in (
        ("oob_low", "below", lambda x: x < olo, (olo - edge, olo)),
        ("oob_high", "above", lambda x: x > ohi, (ohi, ohi + edge)),
    ):
        bound = olo if side == "below" else ohi
        checks.append(
            limit_check(
                key=key,
                label=f"Unwanted {side} {bound:g} MHz (EIRP)",
                f=f,
                a=a,
                in_region=region,
                limit_fn=lambda x: _band_limit(x, sb),
                convert=to_eirp,
                need_lo=need[0],
                need_hi=need[1],
                cite=oob_cite,
                unit="dBm/MHz",
                detail={"edgeMHz": bound, "limitType": sb["oob"]["type"], **conv_detail},
            )
        )
    srcs = restricted_sources(
        trace, rbw, gain, rules["oobRefHz"], cfg.detector, average_trace, peak_trace
    )
    r_lims = {d: restricted_eirp_dbm_per_mhz(lim, d) for d in ("average", "peak")}
    r_cites = {
        "average": cfr(lim, rules["citeRestricted"]),
        "peak": cfr(lim, rules["citeRestrictedPeak"]),
    }
    for r_lo, r_hi in sec["restricted"]:

        def in_restricted(x: float, r_lo: float = r_lo, r_hi: float = r_hi) -> bool:
            return r_lo <= x <= r_hi and not (olo <= x <= ohi)

        checks += restricted_checks(
            key=f"restricted_{r_lo:g}_{r_hi:g}",
            lo=r_lo,
            hi=r_hi,
            traces=srcs,
            in_region=in_restricted,
            limits=r_lims,
            cites=r_cites,
            detail={**conv_detail, "mainDetector": cfg.detector},
        )

    # --- outdoor AP elevation EIRP ----------------------------------------------------------------
    eirp = pow_dbm + gain
    if cls == "apOutdoor":
        e_lim = rules["elevationEirpDbm"]
        label = f"EIRP above {rules['elevationAboveDeg']:g}° elevation"
        e_cite = cfr(lim, rules["citeElevation"])
        e_detail = {"key": "elevation_eirp", "input": "--eirp-above-30deg"}
        if cfg.eirp_above_30deg_dbm is None:
            checks.append(
                Check.info(
                    label,
                    None,
                    e_cite,
                    "dBm",
                    review=rules["elevationReview"],
                    note=ELEVATION_NOTE,
                    detail=e_detail,
                )
            )
        else:
            checks.append(
                Check.at_most(
                    label=label,
                    value=cfg.eirp_above_30deg_dbm,
                    limit=e_lim,
                    cite=e_cite,
                    unit="dBm",
                    review=rules["elevationReview"],
                    detail=e_detail,
                )
            )

    # --- TPC and DFS (requirements, not trace limits) ---------------------------------------------
    tpc, dfs = sec["tpc"], sec["dfs"]
    required = bool(sb["dfs"] and eirp >= tpc["requiredAtEirpDbm"])
    if sb["dfs"]:
        tpc_note = (
            f"TPC required (EIRP ≥ {tpc['requiredAtEirpDbm']:g} dBm)"
            if required
            else f"TPC not required (EIRP < {tpc['requiredAtEirpDbm']:g} dBm)"
        )
    else:
        tpc_note = "TPC applies only in U-NII-2A/2C"
    checks.append(
        Check.info(
            "EIRP (TPC)",
            eirp,
            cfr(lim, tpc["cite"]),
            "dBm",
            note=tpc_note,
            detail={"key": "tpc", "required": required, "eirpDbm": eirp},
        )
    )
    if sb["dfs"]:
        lp = dfs["lowPowerCondition"]
        low = eirp < lp["eirpBelowDbm"] and (psd + gain) < lp["psdBelowDbmPerMHz"]
        thr = dfs["thresholdDbm"]["lowPower" if low else "other"]
        checks.append(
            Check.info(
                "DFS detection threshold",
                thr,
                cfr(lim, dfs["cite"]),
                "dBm",
                note=f"DFS required: detect radar at {thr:g} dBm; {dfs['cacS']:g} s channel check; "
                f"stop traffic in {dfs['closingTxMs']:g} ms, all Tx in {dfs['channelMoveS']:g} s",
                detail={"key": "dfs", "required": True, "lowPower": low},
            )
        )
    else:
        checks.append(
            Check.info(
                "DFS detection threshold",
                None,
                cfr(lim, dfs["cite"]),
                "dBm",
                note=f"DFS not required in {sb_key}",
                detail={"key": "dfs", "required": False, "lowPower": None},
            )
        )
    return Result(tech="unii", checks=checks)
