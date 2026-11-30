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
