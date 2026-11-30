"""Analyzer-style PNG of a run: trace, band, markers, limit lines and a results box.

Every limit drawn comes from the Result (check limits and details), which in turn come from
limits/*.yaml; nothing regulatory is hard-coded here.
"""

from __future__ import annotations

import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from rfcomp.core.result import Check, Result  # noqa: E402
from rfcomp.reports.console import (  # noqa: E402
    DISCLAIMER,
    fmt,
    fmt_margin,
    margin_unit,
    status,
)

WIDTH_PX, HEIGHT_PX, DPI = 1600, 900, 150
COLORS = {
    "trace": "#2a78d6",
    "band": "#1b8a3a",
    "limit": "#c93434",
    "marker6": "#d98a00",
    "marker20": "#7b4bc4",
    "obw": "#7a6a55",
    "psd": "#c93434",
    "PASS": "#1b8a3a",
    "FAIL": "#c93434",
    "INFO": "#55544f",
    "MEASURE": "#d98a00",
    "N/A": "#8a8984",
}


def _margin_text(c: Check) -> str:
    return fmt_margin(c.margin, margin_unit(c.unit))


def plot_run(
    path: Path,
    f: np.ndarray,
    a: np.ndarray,
    result: Result,
    *,
    title: str,
    footer: str,
) -> Path:
    """Write the run plot to `path` (PNG, 1600×900 at 150 dpi)."""
    plt.rcParams["hatch.linewidth"] = 0.6
    fig = plt.figure(figsize=(WIDTH_PX / DPI, HEIGHT_PX / DPI), dpi=DPI)
    # LTE carries a right-hand ERP/EIRP axis: leave room for its label before the results box
    ax = fig.add_axes((0.065, 0.13, 0.58 if result.tech == "lte" else 0.62, 0.76))
    box = fig.add_axes((0.71, 0.13, 0.28, 0.76))
    box.axis("off")
    if result.tech == "cbrs":
        _draw_cbrs(ax, f, a, result)
    elif result.tech == "lte":
        _draw_lte(ax, f, a, result)
    elif result.tech in ("wifi24", "unii"):
        _draw_wifi(ax, f, a, result)
    else:
        _draw_halow(ax, f, a, result)
    _finish(fig, box, result, path, title=title, footer=footer)
    return path


def _draw_halow(ax: plt.Axes, f: np.ndarray, a: np.ndarray, result: Result) -> None:
    bw = result.check("bandwidth")
    obw = result.check("obw")
    psd = result.check("psd")
    be = result.check("band_edge")
    bc = result.check("bw_containment")
    pk = float(bw.detail["peakDbm"])  # type: ignore[arg-type]
    lo, hi = float(be.detail["loMHz"]), float(be.detail["hiMHz"])  # type: ignore[arg-type]
    f0, f1 = float(f[0]), float(f[-1])

    # band and its edges
    ax.axvspan(max(lo, f0), min(hi, f1), color=COLORS["band"], alpha=0.06, lw=0, zorder=0)
    for edge in (lo, hi):
        if f0 <= edge <= f1:
            ax.axvline(edge, color=COLORS["band"], ls="--", lw=1)
            ax.annotate(
                f"{edge:g} MHz",
                (edge, 1),
                xycoords=("data", "axes fraction"),
                xytext=(3, -12),
                textcoords="offset points",
                fontsize=7,
                color=COLORS["band"],
            )

    # 99% OBW: outlined, hatched span (distinct from the filled in-band shading)
    o_l, o_r = float(obw.detail["oLMHz"]), float(obw.detail["oRMHz"])  # type: ignore[arg-type]
    ax.axvspan(
        o_l,
        o_r,
        facecolor="none",
        edgecolor=matplotlib.colors.to_rgba(COLORS["obw"], 0.45),
        hatch="//",
        lw=1.2,
        zorder=0.5,
        label=f"99% OBW {fmt(obw.value, obw.unit)}",
    )
    ax.axvspan(o_l, o_r, facecolor="none", edgecolor=COLORS["obw"], lw=1.2, zorder=0.6)

    # trace
    ax.plot(f, a, color=COLORS["trace"], lw=1, label="Trace (offset applied)", zorder=2)

    # band-edge limit (outside the band only)
    req = float(be.detail["requiredDbc"])  # type: ignore[arg-type]
    be_level = pk - req
    drew_be = False
    for x0, x1 in ((f0, min(lo, f1)), (max(hi, f0), f1)):
        if x1 > x0:
            ax.hlines(
                be_level,
                x0,
                x1,
                color=COLORS["limit"],
                lw=1.4,
                label=None if drew_be else f"Band-edge limit: peak − {req:g} dBc",
            )
            drew_be = True

    # PSD limit at the trace RBW
    rbw = float(psd.detail["rbwHz"])  # type: ignore[arg-type]
    ref = float(psd.detail["refHz"])  # type: ignore[arg-type]
    psd_level = float(psd.limit) + 10 * math.log10(rbw / ref)  # type: ignore[arg-type]
    ax.axhline(
        psd_level,
        color=COLORS["psd"],
        ls=":",
        lw=1.2,
        label=f"PSD limit at RBW {rbw / 1e3:g} kHz: {psd_level:.2f} dBm",
    )

    # 6 dB markers
    n6 = float(bw.detail["nDb"])  # type: ignore[arg-type]
    m1, m2 = float(bw.detail["m1MHz"]), float(bw.detail["m2MHz"])  # type: ignore[arg-type]
    th6 = pk - n6
    ax.plot(
        [m1, m2], [th6, th6], "v", color=COLORS["marker6"], ms=7, zorder=3, label=f"{n6:g} dB M1/M2"
    )
    ax.annotate(
        "",
        (m1, th6 - 4),
        (m2, th6 - 4),
        arrowprops={"arrowstyle": "<->", "color": COLORS["marker6"], "lw": 1},
    )
    ax.annotate(
        f"{n6:g} dB BW {fmt(bw.value, bw.unit)} vs {fmt(bw.limit, bw.unit)} ({status(bw)})",
        ((m1 + m2) / 2, th6 - 4),
        xytext=(0, -12),
        textcoords="offset points",
        ha="center",
        fontsize=8,
        color=COLORS[status(bw)],
        bbox={"boxstyle": "round,pad=0.2", "fc": "white", "ec": "none", "alpha": 0.85},
        zorder=4,
    )

    # 20 dB markers (only when found inside the span)
    if not bc.detail.get("clipped"):
        n20 = float(bc.detail["nDb"])  # type: ignore[arg-type]
        b1, b2 = float(bc.detail["m1MHz"]), float(bc.detail["m2MHz"])  # type: ignore[arg-type]
        ax.plot(
            [b1, b2],
            [pk - n20, pk - n20],
            "^",
            color=COLORS["marker20"],
            ms=7,
            zorder=3,
            label=f"{n20:g} dB M1/M2 ({b1:.3f} / {b2:.3f} MHz)",
        )

    top = math.ceil((max(pk, psd_level) + 8) / 10) * 10
    bottom = max(math.floor((float(np.min(a)) - 5) / 10) * 10, top - 110)
    ax.set_ylim(bottom, top)
    ax.set_xlim(f0, f1)
    ax.set_xlabel("Frequency (MHz)")
    ax.set_ylabel(f"Amplitude (dBm in {rbw / 1e3:g} kHz RBW)")
    ax.grid(True, color="#e3e2dc", lw=0.6)
    ax.legend(loc="upper right", fontsize=6.5, framealpha=0.9)


def _finish(
    fig: plt.Figure, box: plt.Axes, result: Result, path: Path, *, title: str, footer: str
) -> None:
    # results box
    rows = [
        (c.label + (" †" if c.review else ""), _margin_text(c), status(c)) for c in result.checks
    ]
    box.text(0, 1, "Check", fontsize=8, weight="bold", va="top")
    box.text(0.80, 1, "Margin", fontsize=8, weight="bold", va="top", ha="right")
    box.text(0.84, 1, "Result", fontsize=8, weight="bold", va="top")
    step = 0.07 if len(rows) <= 7 else 0.5 / len(rows)
    for i, (label, margin, st) in enumerate(rows):
        y = 0.93 - i * step
        box.text(0, y, label, fontsize=7.5 if len(label) <= 30 else 6.5, va="top")
        box.text(0.80, y, margin, fontsize=7.5, va="top", ha="right")
        box.text(0.84, y, st, fontsize=7.5, va="top", weight="bold", color=COLORS[st])
    y = 0.93 - len(rows) * step - 0.03
    box.text(
        0,
        y,
        f"Overall: {result.verdict}",
        fontsize=11,
        weight="bold",
        va="top",
        color=COLORS[result.verdict],
    )
    na = [c.label for c in result.checks if status(c) == "N/A"]
    notes = [f"Not evaluated: {', '.join(na)}"] if na else []
    notes += [f"• {c.label}: {c.note}" for c in result.checks if c.note]
    if any(c.review for c in result.checks):
        notes.append("† limit pending RF review")
    if notes:
        box.text(0, y - 0.08, "\n".join(notes), fontsize=6.3, va="top", wrap=True, color="#55544f")

    fig.suptitle(
        f"{title} — {result.verdict}",
        fontsize=12,
        weight="bold",
        color=COLORS[result.verdict],
        x=0.065,
        ha="left",
        y=0.965,
    )
    fig.text(0.065, 0.045, footer, fontsize=6.5, color="#55544f")
    fig.text(0.065, 0.02, DISCLAIMER, fontsize=6.5, color="#8a8984")
    fig.savefig(path, dpi=DPI)
    plt.close(fig)


def _draw_cbrs(ax: plt.Axes, f: np.ndarray, a: np.ndarray, result: Result) -> None:
    """Trace as EIRP per RBW, channel, stepped Part 96 mask, EIRP/PSD levels, worst point."""
    from rfcomp.techs.cbrs import mask_limit  # avoid an import cycle at module load

    ch, e10, e1, mk = (result.check(k) for k in ("channel", "eirp10", "psd1", "mask"))
    lo, hi = float(ch.detail["loMHz"]), float(ch.detail["hiMHz"])
    bw, cbsd = float(ch.detail["bwMHz"]), bool(ch.detail["cbsd"])
    gain, rbw = float(e10.detail["gainDbi"]), float(e10.detail["rbwHz"])
    near_w = float(mk.detail["nearWindowHz"])
    f0, f1 = float(f[0]), float(f[-1])
    need_lo, need_hi = float(mk.detail["requiredLoMHz"]), float(mk.detail["requiredHiMHz"])
    x0, x1 = min(f0, need_lo), max(f1, need_hi)
    eirp = a + gain

    ax.axvspan(lo, hi, color=COLORS["band"], alpha=0.10, lw=0, zorder=0, label="Assigned channel")
    # not judged: outside the trace, or within half a mask window of its ends (partial windows)
    half = 0.5  # MHz, half the 1 MHz mask window
    grey = [(x0, f0 + half), (f1 - half, x1)]
    for i, (g0, g1) in enumerate(grey):
        if g1 > g0:
            ax.axvspan(
                g0,
                g1,
                color="#8a8984",
                alpha=0.18,
                lw=0,
                zorder=0.4,
                label="Mask not judged (outside the trace)" if i == 0 and mk.na else None,
            )

    ax.plot(
        f, eirp, color=COLORS["trace"], lw=0.9, zorder=2, label=f"Trace as EIRP (+{gain:g} dBi)"
    )

    # stepped mask converted to EIRP per RBW: limit + gain − 10·log10(window / RBW)
    grid = np.linspace(x0, x1, 6001)
    line = np.full(grid.shape, np.nan)
    for k, x in enumerate(grid):
        ml = mask_limit(float(x), lo, hi, bw, cbsd)
        if ml is None:
            continue
        d = lo - x if x < lo else x - hi
        w = near_w if d <= 1 else 1e6
        line[k] = ml[0] + gain - 10 * math.log10(w / rbw)
    ax.plot(
        grid,
        line,
        color=COLORS["limit"],
        lw=1.3,
        zorder=3,
        label="Part 96 mask (EIRP-referred, per RBW)",
    )

    # EIRP density limits drawn as flat-spectrum equivalents per RBW over the channel
    lv10 = float(e10.limit) - 10 * math.log10(float(e10.detail["windowMHz"]) * 1e6 / rbw)  # type: ignore[arg-type]
    ax.hlines(
        lv10,
        lo,
        hi,
        color=COLORS["limit"],
        ls="--",
        lw=1.1,
        zorder=3,
        label=f"{e10.limit:g} dBm/10 MHz (flat-equivalent {lv10:.1f} dBm/RBW)",
    )
    if e1.limit is not None:
        lv1 = float(e1.limit) - 10 * math.log10(float(e1.detail["windowMHz"]) * 1e6 / rbw)
        ax.hlines(
            lv1,
            lo,
            hi,
            color=COLORS["psd"],
            ls=":",
            lw=1.3,
            zorder=3,
            label=f"{e1.limit:g} dBm/MHz (flat-equivalent {lv1:.1f} dBm/RBW)",
        )

    # worst mask point
    if mk.detail.get("atMHz") is not None and mk.margin is not None:
        at = float(mk.detail["atMHz"])
        y = float(np.interp(at, f, eirp))
        st = status(mk)
        ax.plot(
            [at],
            [y],
            "o",
            ms=6,
            mfc="none",
            mec=COLORS["FAIL" if mk.margin < 0 else "PASS"],
            zorder=4,
        )
        ax.annotate(
            f"Worst mask point {at:.3f} MHz\nmargin {fmt_margin(mk.margin, 'dB')} ({st})\n"
            f"{mk.detail.get('segment', '')}",
            (at, y),
            xytext=(12, 18),
            textcoords="offset points",
            fontsize=7,
            color=COLORS["FAIL" if mk.margin < 0 else "INFO"],
            arrowprops={"arrowstyle": "-", "color": "#8a8984", "lw": 0.8},
            bbox={"boxstyle": "round,pad=0.25", "fc": "white", "ec": "none", "alpha": 0.85},
            zorder=5,
        )

    finite = line[np.isfinite(line)]
    top = math.ceil((float(np.max(eirp)) + 10) / 10) * 10
    low = min(float(np.min(eirp)), float(np.min(finite)) if finite.size else top - 100)
    ax.set_ylim(max(math.floor((low - 5) / 10) * 10, top - 140), top)
    ax.set_xlim(x0, x1)
    ax.set_xlabel("Frequency (MHz)")
    ax.set_ylabel(f"EIRP (dBm in {rbw / 1e3:g} kHz RBW)")
    ax.grid(True, color="#e3e2dc", lw=0.6)
    ax.legend(loc="upper right", fontsize=6.3, framealpha=0.9)


# region checks drawn on the Wi-Fi plot, in drawing order
WIFI_REGION_KEYS = ("band_edge_low", "band_edge_high", "oob_low", "oob_high")


def _restricted_rule(c: Check) -> str:
    """'§15.209 average' or '§15.35(b) peak' for a restricted-band check (detector in detail)."""
    det = c.detail.get("detector")
    if det == "peak":
        return "§15.35(b) peak"
    return "§15.209 average" if det == "average" else "§15.209"


def _draw_wifi(ax: plt.Axes, f: np.ndarray, a: np.ndarray, result: Result) -> None:
    """Wi-Fi 2.4 GHz / U-NII: the trace as EIRP per MHz with every limit on the same axis.

    EIRP/MHz = trace + 10·log10(1 MHz / RBW) + antenna gain, the conversion the restricted-band and
    U-NII out-of-band checks use, so those limits are drawn at their regulatory values. Conducted
    limits (dBc band edge, PSD) are converted the same way (flat-spectrum equivalent). Regions a
    check could not evaluate are greyed; the worst point of every evaluated region check is marked.
    """
    power, psd = result.check("power"), result.check("psd")
    rbw = float(psd.detail["rbwHz"])
    gain = float(power.detail["antennaGainDbi"])
    lo, hi = float(power.detail["loMHz"]), float(power.detail["hiMHz"])
    conv = 10 * math.log10(1e6 / rbw) + gain  # trace (dBm/RBW, conducted) → EIRP dBm/MHz
    eirp = a + conv
    f0, f1 = float(f[0]), float(f[-1])
    regions = [c for c in result.checks if str(c.detail.get("key", "")).startswith("restricted")]
    edges = [c for c in result.checks if c.detail.get("key") in WIFI_REGION_KEYS]

    ax.axvspan(max(lo, f0), min(hi, f1), color=COLORS["band"], alpha=0.06, lw=0, zorder=0)
    for edge in (lo, hi):
        if f0 <= edge <= f1:
            near_right = edge > f0 + 0.85 * (f1 - f0)
            ax.axvline(edge, color=COLORS["band"], ls="--", lw=1)
            ax.annotate(
                f"{edge:g} MHz",
                (edge, 0),
                xycoords=("data", "axes fraction"),
                xytext=(-3 if near_right else 3, 4),
                textcoords="offset points",
                ha="right" if near_right else "left",
                fontsize=7,
                color=COLORS["band"],
            )
    ch_lo, ch_hi = power.detail.get("channelLoMHz"), power.detail.get("channelHiMHz")
    if ch_lo is not None and ch_hi is not None:
        ax.axvspan(
            float(ch_lo),
            float(ch_hi),
            color=COLORS["band"],
            alpha=0.10,
            lw=0,
            zorder=0.1,
            label=f"Channel {float(ch_lo):g}–{float(ch_hi):g} MHz",
        )

    # not evaluated: grey the part of each N/A region inside the view
    drew_na = False
    for c in [*regions, *edges]:
        if status(c) != "N/A" or c.detail.get("needsTrace"):  # not a span problem: no grey
            continue
        n0, n1 = float(c.detail["needLoMHz"]), float(c.detail["needHiMHz"])
        g0, g1 = max(n0, f0), min(n1, f1)
        if g1 > g0:
            ax.axvspan(
                g0,
                g1,
                color="#8a8984",
                alpha=0.18,
                lw=0,
                zorder=0.4,
                label=None if drew_na else "Not evaluated (widen the span)",
            )
            drew_na = True

    ax.plot(
        f, eirp, color=COLORS["trace"], lw=0.9, zorder=2, label=f"Trace as EIRP (+{gain:g} dBi)"
    )

    # restricted bands: §15.209 average and §15.35(b) peak EIRP levels over each band
    labelled: set[str] = set()
    for c in regions:
        r0, r1 = max(float(c.detail["needLoMHz"]), f0), min(float(c.detail["needHiMHz"]), f1)
        level = c.limit if c.limit is not None else c.detail.get("limitDbmPerMHz")
        if r1 <= r0 or level is None:
            continue
        rule = _restricted_rule(c)
        peak = c.detail.get("detector") == "peak"
        if not peak:
            ax.axvspan(r0, r1, color=COLORS["limit"], alpha=0.05, lw=0, zorder=0.2)
        ax.hlines(
            float(level),
            r0,
            r1,
            color=COLORS["limit"],
            lw=1.0 if peak else 1.4,
            ls="--" if peak else "-",
            zorder=3,
            label=(
                None
                if rule in labelled
                else f"Restricted band ({rule}): {float(level):.2f} dBm/MHz"
            ),
        )
        labelled.add(rule)

    # U-NII out-of-band limit (−27 dBm/MHz, or the U-NII-3 mask) outside the sub-band region
    oob = [c for c in edges if c.detail.get("key", "").startswith("oob")]
    if oob:
        from rfcomp.techs.unii import oob_band_limit_dbm_per_mhz  # avoid an import cycle

        sb = str(power.detail["subBand"])
        grid = np.linspace(f0, f1, 4001)
        line = np.array([oob_band_limit_dbm_per_mhz(float(x), sb) for x in grid], dtype=float)
        ax.plot(
            grid,
            line,
            color=COLORS["limit"],
            lw=1.2,
            ls="-.",
            zorder=3,
            label="§15.407(b) out-of-band limit (EIRP)",
        )

    # §15.247(d) dBc requirement, converted to the EIRP axis
    for i, c in enumerate(e for e in edges if e.detail.get("key", "").startswith("band_edge")):
        ref, req = c.detail.get("refDbm"), c.detail.get("effectiveRequiredDbc")
        if ref is None or req is None:
            continue
        x0, x1 = (
            (f0, float(c.detail["edgeMHz"]))
            if c.detail["key"] == "band_edge_low"
            else (float(c.detail["edgeMHz"]), f1)
        )
        if x1 > x0:
            ax.hlines(
                float(ref) - float(req) + conv,
                x0,
                x1,
                color=COLORS["marker6"],
                ls="--",
                lw=1.2,
                zorder=3,
                label=f"§15.247(d): peak − {float(c.detail['requiredDbc']):g} dBc"
                if i == 0
                else None,
            )

    # PSD limit as a flat-spectrum level on the EIRP axis
    if psd.limit is not None:
        ref_hz = float(psd.detail["refHz"])
        psd_level = float(psd.limit) + 10 * math.log10(rbw / ref_hz) + conv
        ax.hlines(
            psd_level,
            max(lo, f0),
            min(hi, f1),
            color=COLORS["psd"],
            ls=":",
            lw=1.2,
            zorder=3,
            label=f"PSD limit {psd.limit:.2f} {psd.unit} (at RBW, as EIRP)",
        )

    # worst point of every evaluated region check; annotate the lowest margin
    marks = []
    for c in [*edges, *regions]:
        at, lv = c.detail.get("worstMHz"), c.detail.get("worstLevel")
        if at is None or lv is None or status(c) == "N/A":
            continue
        y = float(lv) + (conv if c.unit == "dBc" else 0.0)  # dBc checks keep the trace level
        marks.append((c.margin if c.margin is not None else math.inf, float(at), y, c))
    for _m, at, y, c in marks:
        ax.plot(
            [at],
            [y],
            "o",
            ms=6,
            mfc="none",
            zorder=4,
            mec=COLORS["FAIL" if c.passed is False else "PASS"],
        )
    if marks:
        m, at, y, c = min(marks, key=lambda t: t[0])
        right = at > (f0 + f1) / 2  # keep the label inside the axes
        ax.annotate(
            f"Worst point {at:.3f} MHz\n{c.label}\nmargin {_margin_text(c)} ({status(c)})",
            (at, y),
            xytext=(-12 if right else 12, 18),
            ha="right" if right else "left",
            textcoords="offset points",
            fontsize=7,
            color=COLORS["FAIL" if c.passed is False else "INFO"],
            arrowprops={"arrowstyle": "-", "color": "#8a8984", "lw": 0.8},
            bbox={"boxstyle": "round,pad=0.25", "fc": "white", "ec": "none", "alpha": 0.85},
            zorder=5,
        )

    levels = [
        float(np.max(eirp)),
        *(
            ln.get_segments()[0][0][1]
            for ln in ax.collections
            if hasattr(ln, "get_segments") and ln.get_segments()
        ),
    ]
    top = math.ceil((max(levels) + 8) / 10) * 10
    ax.set_ylim(max(math.floor((float(np.min(eirp)) - 5) / 10) * 10, top - 140), top)
    ax.set_xlim(f0, f1)
    ax.set_xlabel("Frequency (MHz)")
    ax.set_ylabel(f"EIRP (dBm/MHz) = trace in {rbw / 1e3:g} kHz RBW + {conv - gain:.2f} dB + G")
    ax.grid(True, color="#e3e2dc", lw=0.6)
    ax.legend(loc="upper right", fontsize=6.3, framealpha=0.9)


def _worst_marker(
    ax: plt.Axes, f: np.ndarray, a: np.ndarray, c: Check, label: str, corner: str
) -> None:
    """Circle the worst point; its note sits in a bottom corner ("left"/"right") with a leader."""
    if c.detail.get("atMHz") is None or c.margin is None:
        return
    at = float(c.detail["atMHz"])
    y = float(np.interp(at, f, a))
    color = COLORS["FAIL" if c.margin < 0 else "PASS"]
    ax.plot([at], [y], "o", ms=6, mfc="none", mec=color, zorder=4)
    ax.annotate(
        f"{label} {at:.3f} MHz\nmargin {fmt_margin(c.margin, 'dB')} ({status(c)})\n"
        f"{c.detail.get('segment', '')}",
        (at, y),
        xytext=(0.02 if corner == "left" else 0.98, 0.03),
        ha=corner,
        va="bottom",
        textcoords="axes fraction",
        fontsize=7,
        color=COLORS["FAIL" if c.margin < 0 else "INFO"],
        arrowprops={"arrowstyle": "-", "color": "#8a8984", "lw": 0.8},
        bbox={"boxstyle": "round,pad=0.25", "fc": "white", "ec": "none", "alpha": 0.85},
        zorder=5,
    )


def _draw_lte(ax: plt.Axes, f: np.ndarray, a: np.ndarray, result: Result) -> None:
    """Conducted trace per RBW, channel and uplink band, −13 dBm mask with near-edge windows,
    Band 13 public-safety limit, the ERP/EIRP limit as a flat-equivalent level, worst points.
    A right-hand axis shows the same levels as ERP/EIRP (conducted + gain, − 2.15 dB for ERP)."""
    ch, pw, mk = (result.check(k) for k in ("channel", "power", "mask"))
    ps = next((c for c in result.checks if c.detail.get("key") == "mask_ps"), None)
    lo, hi = float(ch.detail["loMHz"]), float(ch.detail["hiMHz"])
    ul_lo, ul_hi = float(ch.detail["bandLoMHz"]), float(ch.detail["bandHiMHz"])
    rbw, gain = float(pw.detail["rbwHz"]), float(pw.detail["gainDbi"])
    rad_shift = float(pw.detail["erpDbm"] if pw.label == "ERP" else pw.detail["eirpDbm"]) - float(
        pw.detail["conductedDbm"]
    )
    near_hz, far_hz = float(mk.detail["nearWindowHz"]), float(mk.detail["farWindowHz"])
    near_w = float(mk.detail["nearWidthMHz"])
    f0, f1 = float(f[0]), float(f[-1])
    need = [float(mk.detail["requiredLoMHz"]), float(mk.detail["requiredHiMHz"])]
    if ps is not None:
        need += [float(ps.detail["requiredLoMHz"]), float(ps.detail["requiredHiMHz"])]
    x0, x1 = min(f0, *need), max(f1, *need)

    ax.axvspan(lo, hi, color=COLORS["band"], alpha=0.10, lw=0, zorder=0, label="Channel")
    for edge in (ul_lo, ul_hi):
        if x0 <= edge <= x1:
            ax.axvline(edge, color=COLORS["band"], ls="--", lw=1)
            ax.annotate(
                f"{edge:g} MHz",
                (edge, 1),
                xycoords=("data", "axes fraction"),
                xytext=(3, -12),
                textcoords="offset points",
                fontsize=7,
                color=COLORS["band"],
            )
    # not judged: outside the trace, or within half a window of its ends (partial windows)
    half = far_hz / 2e6
    for i, (g0, g1) in enumerate([(x0, f0 + half), (f1 - half, x1)]):
        if g1 > g0:
            ax.axvspan(
                g0,
                g1,
                color="#8a8984",
                alpha=0.18,
                lw=0,
                zorder=0.4,
                label="Not judged (outside the trace)" if i == 0 else None,
            )

    ax.plot(
        f, a, color=COLORS["trace"], lw=0.9, zorder=2, label="Trace, conducted (offset applied)"
    )

    # −13 dBm mask per RBW: limit − 10·log10(window / RBW), near-edge window close to the block
    grid = np.linspace(x0, x1, 8001)
    line = np.full(grid.shape, np.nan)
    lim13 = float(mk.detail["limitDbm"])
    for k, x in enumerate(grid):
        if lo <= x <= hi:
            continue
        d = lo - x if x < lo else x - hi
        line[k] = lim13 - 10 * math.log10((near_hz if d <= near_w else far_hz) / rbw)
    ax.plot(
        grid,
        line,
        color=COLORS["limit"],
        lw=1.3,
        zorder=3,
        label=f"{lim13:g} dBm mask per RBW ({_hz(far_hz)}; {_hz(near_hz)} within "
        f"{_hz(near_w * 1e6)} of the channel)",
    )
    lows = [float(np.nanmin(line))]

    if ps is not None:
        for i, r in enumerate(ps.detail["ranges"]):
            lv = float(r["limitDbm"]) - 10 * math.log10(float(r["windowHz"]) / rbw)
            lows.append(lv)
            ax.hlines(
                lv,
                float(r["loMHz"]),
                float(r["hiMHz"]),
                color=COLORS["psd"],
                ls=":",
                lw=1.6,
                zorder=3,
                label=f"Public safety {r['limitDbm']:g} dBm/{_hz(float(r['windowHz']))} per RBW"
                if i == 0
                else None,
            )

    # power limit as a flat-equivalent conducted level per RBW over the channel
    highs = [float(np.max(a))]
    if pw.limit is not None:
        cond = float(pw.limit) - rad_shift
        lv = cond - 10 * math.log10((hi - lo) * 1e6 / rbw)
        ax.hlines(
            lv,
            lo,
            hi,
            color=COLORS["limit"],
            ls="--",
            lw=1.1,
            zorder=3,
            label=f"{pw.label} limit {pw.limit:g} dBm (flat-equivalent {lv:.1f} dBm/RBW)",
        )
        highs.append(lv)

    mid = (lo + hi) / 2
    side = "left" if float(mk.detail.get("atMHz", lo)) < mid else "right"
    _worst_marker(ax, f, a, mk, "Worst mask point", side)
    if ps is not None:
        _worst_marker(
            ax, f, a, ps, "Worst public-safety point", "right" if side == "left" else "left"
        )

    top = math.ceil((max(highs) + 10) / 10) * 10
    low = min(float(np.min(a)), *lows)
    ax.set_ylim(max(math.floor((low - 5) / 10) * 10, top - 150), top)
    ax.set_xlim(x0, x1)
    ax.set_xlabel("Frequency (MHz)")
    ax.set_ylabel(f"Conducted (dBm in {rbw / 1e3:g} kHz RBW)")
    sec = ax.secondary_yaxis("right", functions=(lambda y: y + rad_shift, lambda y: y - rad_shift))
    sec.set_ylabel(
        f"{pw.label} (dBm in {rbw / 1e3:g} kHz RBW, {gain:+g} dBi"
        + (", − 2.15 dB)" if pw.label == "ERP" else ")"),
        fontsize=8,
    )
    ax.grid(True, color="#e3e2dc", lw=0.6)
    ax.legend(loc="upper right", fontsize=6, framealpha=0.9)


def _hz(h: float) -> str:
    return f"{h / 1e6:g} MHz" if h >= 1e6 else f"{h / 1e3:g} kHz"
