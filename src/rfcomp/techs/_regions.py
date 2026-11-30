"""Region checks shared by the Wi-Fi modules: worst point in a frequency region vs a limit.

Coverage rule (docs/MIGRATION_PLAN.md, "Intentional differences"): a region check is judged only
when the trace covers the part of the region it must cover (`need_lo`–`need_hi`). A violation found
in the covered part is a FAIL whatever the coverage; otherwise an incompletely covered region is N/A
with a "widen the span" note, never a PASS.
"""

from __future__ import annotations

import math
from collections.abc import Callable

import numpy as np

from rfcomp.core.measure import worst_margin
from rfcomp.core.result import Check

Detail = dict[str, float | bool | str | None]


def widen_note(need_lo: float, need_hi: float) -> str:
    """'Widen the span to cover X–Y MHz.' (or to reach the finite end of an open region)."""
    if math.isinf(need_lo):
        return f"Widen the span to reach {need_hi:g} MHz."
    if math.isinf(need_hi):
        return f"Widen the span to reach {need_lo:g} MHz."
    return f"Widen the span to cover {need_lo:g}–{need_hi:g} MHz."


def covers(f: np.ndarray, need_lo: float, need_hi: float) -> bool:
    """True when the trace spans [need_lo, need_hi] (an infinite end needs no coverage)."""
    return bool(f[0] <= need_lo or math.isinf(need_lo)) and bool(
        f[-1] >= need_hi or math.isinf(need_hi)
    )


def limit_check(
    *,
    key: str,
    label: str,
    f: np.ndarray,
    a: np.ndarray,
    in_region: Callable[[float], bool],
    limit_fn: Callable[[float], float],
    convert: Callable[[float, float], float],
    need_lo: float,
    need_hi: float,
    cite: str,
    unit: str,
    review: bool = False,
    detail: Detail | None = None,
) -> Check:
    """Absolute limit (e.g. EIRP per MHz): pass when every point in the region is <= its limit.

    `value` is the converted level at the worst-margin point and `limit` the limit there, so
    margin = limit − value, as the legacy `worstMargin` computes it.
    """
    w = worst_margin(f, a, lambda x: limit_fn(x) if in_region(x) else None, convert)
    covered = covers(f, need_lo, need_hi)
    d: Detail = {
        "key": key,
        "needLoMHz": need_lo,
        "needHiMHz": need_hi,
        "covered": covered,
        "worstMHz": None if w is None else w.at,
        "worstLevel": None if w is None else w.level,
        "worstLimit": None if w is None else w.limit,
        "worstMargin": None if w is None else w.margin,
        **(detail or {}),
    }
    if w is None or (w.margin >= 0 and not covered):
        return Check.info(
            label, None, cite, unit, review=review, note=widen_note(need_lo, need_hi), detail=d
        )
    note = None if covered else f"Partial span; {widen_note(need_lo, need_hi)}"
    return Check(
        label=label,
        value=w.level,
        limit=w.limit,
        margin=w.margin,
        passed=w.margin >= 0,
        cite=cite,
        unit=unit,
        sense="max",
        review=review,
        note=note,
        detail=d,
    )


def dbc_check(
    *,
    key: str,
    label: str,
    f: np.ndarray,
    a: np.ndarray,
    in_region: Callable[[float], bool],
    ref_dbm: float,
    required_dbc: float,
    need_lo: float,
    need_hi: float,
    cite: str,
    floor_dbm: float | None = None,
    review: bool = False,
    detail: Detail | None = None,
) -> Check:
    """Relative limit: pass when ref − (highest point in the region) >= the required attenuation.

    `floor_dbm` (trace units) caps the requirement: no attenuation below that level is required
    (§15.247(d): "Attenuation below the general limits specified in §15.209(a) is not required"),
    so the requirement is min(required_dbc, ref − floor_dbm).
    """
    m, at = -math.inf, None
    for i in range(len(f)):
        fi = float(f[i])
        if in_region(fi) and a[i] > m:
            m, at = float(a[i]), fi
    covered = covers(f, need_lo, need_hi)
    dbc = None if at is None else ref_dbm - m
    req = required_dbc if floor_dbm is None else min(required_dbc, ref_dbm - floor_dbm)
    d: Detail = {
        "key": key,
        "needLoMHz": need_lo,
        "needHiMHz": need_hi,
        "covered": covered,
        "refDbm": ref_dbm,
        "worstMHz": at,
        "worstLevel": None if at is None else m,
        "worstDbc": dbc,
        "requiredDbc": required_dbc,
        "floorDbm": floor_dbm,
        "effectiveRequiredDbc": req,
        **(detail or {}),
    }
    if dbc is None or (dbc >= req and not covered):
        return Check.info(
            label, None, cite, "dBc", review=review, note=widen_note(need_lo, need_hi), detail=d
        )
    notes = [] if covered else [f"Partial span; {widen_note(need_lo, need_hi)}"]
    if req < required_dbc:
        notes.append(
            f"Requirement {req:.2f} dBc: attenuation below the §15.209 level is not required."
        )
    return Check.at_least(
        label=label,
        value=dbc,
        limit=req,
        cite=cite,
        unit="dBc",
        review=review,
        note=" ".join(notes) or None,
        detail=d,
    )


# --- restricted bands: both §15.35(b) detectors -------------------------------------------------
DETECTORS = ("average", "peak")
NEEDS_TRACE = {
    "average": "needs an average-detector trace (--average-trace FILE or rerun with --detector "
    "average)",
    "peak": "needs a peak-detector trace (--peak-trace FILE or rerun with --detector peak)",
}


class RestrictedSource:
    """One trace of a restricted-band measurement: frequency, level, and its EIRP conversion."""

    def __init__(
        self,
        f: np.ndarray,
        a: np.ndarray,
        convert: Callable[[float, float], float],
        rbw_hz: float,
        source: str,
    ) -> None:
        self.f, self.a, self.convert, self.rbw_hz, self.source = f, a, convert, rbw_hz, source


def restricted_checks(
    *,
    key: str,
    lo: float,
    hi: float,
    traces: dict[str, RestrictedSource],
    in_region: Callable[[float], bool],
    limits: dict[str, float],
    cites: dict[str, str],
    unit: str = "dBm/MHz",
    detail: Detail | None = None,
) -> list[Check]:
    """§15.205 restricted band judged for both detectors (§15.35(b): above 1 GHz the average and
    the peak limit both apply). Returns [average check, peak check].

    `traces` maps "average"/"peak" to the trace taken with that detector (at least one). Each
    check is judged on its own detector's trace. Without an average trace, the peak trace bounds
    the average from above: it PASSES the average check when it is within the average limit;
    otherwise the average check is N/A (needs an average trace), never PASS. Without a peak trace
    the peak check is N/A (needs a peak trace).
    """
    out: list[Check] = []
    for det in DETECTORS:
        k = key if det == "average" else f"{key}_peak"
        label = f"Restricted {lo:g}–{hi:g} (EIRP, {det})"
        base: Detail = {
            **(detail or {}),
            "detector": det,
            "limitDbmPerMHz": limits[det],
            "loMHz": lo,
            "hiMHz": hi,
        }
        src = traces.get(det)
        bound = det == "average" and src is None and "peak" in traces
        if bound:
            src = traces["peak"]
        if src is None:
            out.append(
                Check.info(
                    label,
                    None,
                    cites[det],
                    unit,
                    na=True,
                    note=f"Not evaluated: {NEEDS_TRACE[det]}.",
                    detail={
                        "key": k,
                        "needLoMHz": lo,
                        "needHiMHz": hi,
                        "needsTrace": det,
                        "source": None,
                        **base,
                    },
                )
            )
            continue
        c = limit_check(
            key=k,
            label=label,
            f=src.f,
            a=src.a,
            in_region=in_region,
            limit_fn=lambda _x, lv=limits[det]: lv,
            convert=src.convert,
            need_lo=lo,
            need_hi=hi,
            cite=cites[det],
            unit=unit,
            detail={**base, "rbwHz": src.rbw_hz, "source": "peak-bound" if bound else src.source},
        )
        if bound and c.passed is True:
            c = c.model_copy(
                update={
                    "note": "Judged on the peak-detector trace: it is within the average limit, "
                    "and the average cannot exceed the peak."
                }
            )
        elif bound and c.passed is False:
            c = Check.info(
                label,
                None,
                cites[det],
                unit,
                na=True,
                note=f"Not evaluated: the peak-detector trace reaches {c.value:.2f} {unit}, above "
                f"the average limit {limits[det]:.2f} {unit}; {NEEDS_TRACE[det]}.",
                detail={**c.detail, "needsTrace": det},
            )
        out.append(c)
    return out
