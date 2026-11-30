"""Plain-text and JSON rendering of a Result (CLI output).

Display rounding only: dB values to 0.01 dB, bandwidths to 1 Hz (shown in kHz). Verdicts come from
the full-precision comparison in the tech module.
"""

from __future__ import annotations

from typing import Any

from rfcomp.core.result import Check, Result

DISCLAIMER = (
    "Pre-compliance reference, not legal advice. "
    "Confirm against current eCFR and FCC KDB procedures."
)


def fmt(v: float | None, unit: str) -> str:
    """Format a value for display: Hz as kHz (3 dp), dB-like units 2 dp, kHz 3 dp."""
    if v is None:
        return "—"
    if unit == "Hz":
        return f"{v / 1e3:.3f} kHz"
    if unit == "kHz":
        return f"{v:.3f} kHz"
    if unit == "ratio":  # exposure ratios: 4 decimals (0.0001 ≈ 0.0004 dB)
        return f"{v:.4f}"
    return f"{v:.2f} {unit}".rstrip()


def fmt_margin(v: float | None, unit: str) -> str:
    """Margin display. A value past its limit by less than half a display step would round to
    "-0.00"; show it as "<0.01 over" (or "<0.001 over" for kHz) so a FAIL never reads as zero."""
    if v is None:
        return "—"
    decimals = 3 if unit in ("Hz", "kHz") else 4 if unit == "ratio" else 2
    shown = v / 1e3 if unit == "Hz" else v
    step = 10.0**-decimals
    if -step / 2 < shown < 0:
        return f"<{step:.{decimals}f} over"
    return fmt(v, unit)


def margin_unit(unit: str) -> str:
    """A margin between two dBm (or dBc) levels is in dB."""
    return "dB" if unit.startswith(("dBm", "dBc")) else unit


def status(c: Check) -> str:
    if c.measure:
        return "MEASURE"
    if c.passed is None:
        return "N/A" if c.na or c.value is None else "INFO"
    return "PASS" if c.passed else "FAIL"


def _label(c: Check) -> str:
    return c.label + (" [RF review]" if c.review else "")


def cells(c: Check) -> tuple[str, str, str]:
    """(value, limit, margin) display text for one check."""
    d = c.detail
    if d.get("key") == "bw_containment":
        # markers and band in MHz; margin is the clearance to the nearer band edge
        band = f"{float(d['loMHz']):.3f}–{float(d['hiMHz']):.3f} MHz"  # type: ignore[arg-type]
        if c.passed is None:
            return "—", band, "—"
        markers = f"M1 {float(d['m1MHz']):.3f} / M2 {float(d['m2MHz']):.3f} MHz"  # type: ignore[arg-type]
        return markers, band, fmt_margin(c.margin, c.unit)
    if d.get("key") in ("channel", "channel_containment"):  # edges vs band, margin = clearance
        edges = f"{float(d['loMHz']):.3f}–{float(d['hiMHz']):.3f} MHz"
        band = f"{float(d['bandLoMHz']):g}–{float(d['bandHiMHz']):g} MHz"
        return edges, band, fmt_margin(c.margin, c.unit)
    if d.get("key") in ("im_restricted", "im_restricted_licensed", "im_receiver"):
        # product range vs the nearest restricted band (or the receivers it lands on);
        # margin = clearance, 1 kHz resolution; 0 touches the band edge (inside the band)
        rng = f"{float(d['loMHz']):.3f}–{float(d['hiMHz']):.3f} MHz"
        if d["key"] == "im_receiver":
            target = ", ".join(str(r["name"]) for r in d["receivers"])
        else:
            target = f"{float(d['bandLoMHz']):g}–{float(d['bandHiMHz']):g} MHz"
        gap = "—" if c.value is None else f"{c.value:.3f} MHz"
        return rng, target, gap
    if d.get("key") in ("mask", "mask_ps") and c.value is not None:
        # level in the measurement window vs the limit: per MHz (CBRS) or in the window (LTE)
        w, in_win = float(d["windowHz"]), bool(d.get("limitInWindow"))
        khz = f"{w / 1e3:.4g}" if in_win else f"{w / 1e3:.0f}"
        win = f"{w / 1e6:g} MHz" if w >= 1e6 else f"{khz} kHz"
        value = f"{c.value:.2f} dBm/{win}"
        frac = d.get("nearEbwFrac")
        if frac and d.get("key") == "mask" and w == d.get("nearWindowHz"):
            # the near-edge window is a fraction of the EBW: say so, so a narrow window doesn't
            # read as mismatched with a per-MHz limit
            kind = f"{float(frac) * 100:g}% EBW window"
            if w == d.get("nearMinRbwHz"):
                kind += f", {w / 1e3:g} kHz floor"
            value = f"{c.value:.2f} dBm in {w / 1e3:.4g} kHz ({kind})"
        return (
            value,
            f"{c.limit:.2f} dBm/{win if in_win else 'MHz'}",
            fmt_margin(c.margin, margin_unit(c.unit)),
        )
    return fmt(c.value, c.unit), fmt(c.limit, c.unit), fmt_margin(c.margin, margin_unit(c.unit))


def overall(result: Result) -> str:
    """'Overall: PASS', with the number of MEASURE items and any check not evaluated (N/A)."""
    na = [c.label for c in result.checks if status(c) == "N/A"]
    n_measure = sum(1 for c in result.checks if c.measure)
    extra = []
    if n_measure:
        extra.append(f"{n_measure} product{'s' if n_measure != 1 else ''} to measure")
    if na:
        extra.append(f"not evaluated: {', '.join(na)}")
    return f"Overall: {result.verdict}" + (f" ({'; '.join(extra)})" if extra else "")


def table(result: Result, header: list[str] | None = None) -> str:
    rows = [("Check", "Value", "Limit", "Margin", "Result", "Cite")]
    for c in result.checks:
        rows.append((_label(c), *cells(c), status(c), c.cite))
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    right = {1, 2, 3}

    def line(r: tuple[str, ...]) -> str:
        cells = [r[i].rjust(w) if i in right else r[i].ljust(w) for i, w in enumerate(widths)]
        return "  ".join(cells).rstrip()

    out = list(header or [])
    out += [line(rows[0]), "  ".join("-" * w for w in widths)]
    out += [line(r) for r in rows[1:]]
    notes = [f"  {c.label}: {c.note}" for c in result.checks if c.note]
    if notes:
        out += ["", "Notes:", *notes]
    out += ["", overall(result), "", DISCLAIMER]
    return "\n".join(out)


def as_json(result: Result, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        **(extra or {}),
        "tech": result.tech,
        "verdict": result.verdict,
        "checks": [{**c.model_dump(), "status": status(c)} for c in result.checks],
        "disclaimer": DISCLAIMER,
    }
