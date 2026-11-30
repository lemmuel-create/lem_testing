"""PNG plots for `rfcomp coloc` runs (1600 px wide at 150 dpi, like the trace plots).

- im:   products on a log-frequency axis by lane (harmonics, 2nd/3rd/5th-order IM) against the
        §15.205 restricted bands and the host's receive bands (GNSS L1 highlighted);
- mpe:  one exposure-ratio bar per radio and the sum, against the 1.0 limit;
- plan: the certification paths and the test matrix as a table.

Status colour always comes with a text label (PASS / FAIL / INFO / N/A). Every band and limit drawn
comes from the run's results, which come from limits/*.yaml.
"""

from __future__ import annotations

import math
import textwrap
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Patch, Rectangle  # noqa: E402

from rfcomp.coloc.im import (  # noqa: E402
    ImRun,
    part15_source,
    rx_bands_of,  # noqa: E402
)
from rfcomp.coloc.mpe import MpeRun  # noqa: E402
from rfcomp.coloc.plan import PlanRun  # noqa: E402
from rfcomp.coloc.radios import radio_name, tx_range  # noqa: E402
from rfcomp.limits import load as load_limits  # noqa: E402
from rfcomp.reports.console import DISCLAIMER, status  # noqa: E402
from rfcomp.reports.plot import COLORS, DPI, HEIGHT_PX, WIDTH_PX, _finish  # noqa: E402

INK = "#26251f"
MUTED = "#55544f"
GRID = "#e4e2dc"
LICENSED = "#3a8f8a"  # restricted band, licensed sources only (INFO)
MEASURE = COLORS["MEASURE"]  # restricted band, Part 15 source: level to measure
RECEIVER = "#7b4bc4"  # lands on a host receiver (INFO)
CLEAR = "#8a8984"
GNSS = "#7b4bc4"
FMIN, FMAX = 30.0, 40000.0


def _title(fig: plt.Figure, title: str, verdict: str) -> None:
    fig.suptitle(
        f"{title} — {verdict}",
        fontsize=12,
        weight="bold",
        color=COLORS[verdict],
        x=0.065,
        ha="left",
        y=0.965,
    )


def _footer(fig: plt.Figure, footer: str) -> None:
    fig.text(0.065, 0.045, footer, fontsize=6.5, color=MUTED)
    fig.text(0.065, 0.02, DISCLAIMER, fontsize=6.5, color=CLEAR)


def _freq_label(f: float) -> str:
    return f"{f / 1000:g} GHz" if f >= 1000 else f"{f:g} MHz"


# ---------------------------------------------------------------------------------------------- im
def plot_im(path: Path, run: ImRun, *, title: str, footer: str) -> Path:
    radios, prods = run.radios, run.products
    fcc = load_limits().fcc
    lanes = ["Restricted (§15.205)", "Host receivers", "Transmitters", "Harmonics"]
    lanes += ["2nd-order IM", "3rd-order IM"]
    if any(p.kind == "5th-order IM" for p in prods):
        lanes.append("5th-order IM")
    lane = {n: k for k, n in enumerate(lanes)}
    fig = plt.figure(figsize=(WIDTH_PX / DPI, HEIGHT_PX / DPI), dpi=DPI)
    ax = fig.add_axes((0.14, 0.28, 0.52, 0.61))
    box = fig.add_axes((0.70, 0.13, 0.29, 0.76))
    box.axis("off")
    ax.set_xscale("log")
    ax.set_xlim(FMIN, FMAX)
    ax.set_ylim(len(lanes) - 0.5, -0.5)
    ax.set_yticks(range(len(lanes)), lanes, fontsize=8, color=INK)
    ticks = [30, 100, 300, 1000, 3000, 10000, 40000]
    ax.set_xticks(ticks, [_freq_label(t) for t in ticks], fontsize=7.5, color=MUTED)
    ax.minorticks_off()
    ax.grid(axis="x", color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    for s in ax.spines.values():
        s.set_color("#b9b7b0")
    ax.set_xlabel("Frequency", fontsize=8, color=MUTED)

    def bar(k: int, lo: float, hi: float, color: str, alpha: float = 1.0, h: float = 0.56) -> None:
        lo, hi = max(lo, FMIN), min(hi, FMAX)
        if hi < FMIN or lo > FMAX:
            return
        w = max(hi - lo, lo * 0.006)  # narrow products stay visible on the log axis
        ax.add_patch(Rectangle((lo, k - h / 2), w, h, color=color, alpha=alpha, linewidth=0))

    for b in fcc["restrictedBands15205"]["mhz"]:
        lo, hi = max(b[0], FMIN), min(b[1], FMAX)
        if hi > lo:
            ax.axvspan(lo, hi, color=COLORS["limit"], alpha=0.07, linewidth=0)
            bar(lane["Restricted (§15.205)"], lo, hi, COLORS["limit"], 0.55)
    gnss_l1 = None
    rx_names: set[str] = set()
    for r in radios:
        for lo, hi, n in rx_bands_of(r):
            bar(lane["Host receivers"], lo, hi, RECEIVER, 0.75)
            rx_names.add(n)
            if n == "GNSS L1":
                gnss_l1 = (lo, hi)
    if gnss_l1:
        ax.axvspan(*gnss_l1, color=GNSS, alpha=0.3, linewidth=0)
        for f in gnss_l1:
            ax.axvline(f, color=GNSS, linewidth=0.8, linestyle="--")
        ax.text(
            math.sqrt(gnss_l1[0] * gnss_l1[1]),
            -0.5,
            "GNSS L1",
            ha="center",
            va="bottom",
            fontsize=7,
            color=INK,
            weight="bold",
        )
    tx = sorted(((g, i) for i, r in enumerate(radios) if (g := tx_range(r))), key=lambda x: x[0])
    for k, (g, i) in enumerate(tx):
        bar(lane["Transmitters"], g[0], g[1], COLORS["trace"])
        ax.text(
            g[1] * 1.04,
            lane["Transmitters"] + (-0.3 if k % 2 == 0 else 0.3),  # stagger close labels
            radio_name(radios, radios[i], i),
            fontsize=6.3,
            va="center",
            color=INK,
        )
    lane_of = {
        "Harmonic": "Harmonics",
        "2nd-order IM": "2nd-order IM",
        "3rd-order IM": "3rd-order IM",
        "5th-order IM": "5th-order IM",
    }
    for p in prods:
        if p.restricted and part15_source(radios, p):
            color, alpha = MEASURE, 1.0
        elif p.restricted:
            color, alpha = LICENSED, 0.9
        elif p.rx:
            color, alpha = RECEIVER, 0.9
        else:
            color, alpha = CLEAR, 0.45
        bar(lane[lane_of[p.kind]], p.rng[0], p.rng[1], color, alpha, h=0.42)
    legend = [
        Patch(color=COLORS["limit"], alpha=0.45, label="Restricted band (§15.205)"),
        Patch(color=MEASURE, label="In a restricted band, Part 15 source (MEASURE)"),
        Patch(color=LICENSED, label="Restricted band, licensed sources only (INFO)"),
        Patch(color=RECEIVER, label="On a host receiver (INFO, desense)"),
        Patch(color=CLEAR, alpha=0.45, label="Clear"),
        Patch(color=COLORS["trace"], label="Transmitter channel"),
    ]
    if gnss_l1:
        legend.append(Patch(color=GNSS, alpha=0.3, label="GNSS L1 receive band"))
    ax.legend(
        handles=legend,
        loc="upper center",
        bbox_to_anchor=(0.5, -0.09),
        ncol=2,
        fontsize=6.8,
        frameon=False,
    )

    # results box: counts, channel checks, the failing products
    res = run.result
    fails = [c for c in res.checks if c.measure]
    lic = [
        c
        for c in res.checks
        if c.detail.get("key") == "im_restricted_licensed" and c.detail["restricted"]
    ]
    rx = [c for c in res.checks if c.detail.get("key") == "im_receiver"]
    lines: list[tuple[str, str, str]] = [
        (
            f"{len(prods)} products",
            "",
            "INFO",
        ),
    ]
    for c in res.checks:
        if c.detail.get("key") == "channel":
            lines.append((c.label, f"{c.margin:.2f} MHz", status(c)))
    lines.append(
        (f"To measure (Part 15 in restricted): {len(fails)}", "", "MEASURE" if fails else "PASS")
    )
    lines.append((f"Restricted band, licensed only: {len(lic)}", "", "INFO"))
    lines.append((f"On a host receiver: {len(rx)}", "", "INFO"))
    l1 = [p for p in prods if any(b.n == "GNSS L1" for b in p.rx)]
    if l1:
        lines.append((f"GNSS desense risk: {len(l1)} on GNSS L1", "", "INFO"))
    box.text(0, 1, "Check", fontsize=8, weight="bold", va="top")
    box.text(0.80, 1, "Margin", fontsize=8, weight="bold", va="top", ha="right")
    box.text(0.84, 1, "Result", fontsize=8, weight="bold", va="top")
    y = 0.93
    for label, margin, st in lines:
        if len(label) > 38:
            label = label[:37] + "…"
        box.text(0, y, label, fontsize=7 if len(label) <= 32 else 6.2, va="top")
        box.text(0.80, y, margin, fontsize=7, va="top", ha="right")
        box.text(0.84, y, st, fontsize=7, va="top", weight="bold", color=COLORS[st])
        y -= 0.05
    if fails:
        y -= 0.01
        box.text(
            0, y, "To measure, ≤ §15.209 level (first 10):", fontsize=7, weight="bold", va="top"
        )
        y -= 0.045
        for c in fails[:10]:
            d = c.detail
            box.text(0, y, f"{d['label']}", fontsize=6.2, va="top")
            box.text(
                1.0, y, f"{d['loMHz']:.1f}–{d['hiMHz']:.1f} MHz", fontsize=6.2, va="top", ha="right"
            )
            y -= 0.036
        if len(fails) > 10:
            box.text(
                0,
                y,
                f"+{len(fails) - 10} more in the products CSV",
                fontsize=6.2,
                va="top",
                color=MUTED,
            )
            y -= 0.036
    box.text(
        0,
        y - 0.02,
        f"Overall: {res.verdict}" + (f" ({len(fails)} to measure)" if fails else ""),
        fontsize=11,
        weight="bold",
        va="top",
        color=COLORS[res.verdict],
    )
    _title(fig, title, res.verdict)
    _footer(fig, footer)
    fig.savefig(path, dpi=DPI)
    plt.close(fig)
    return path


# --------------------------------------------------------------------------------------------- mpe
def plot_mpe(path: Path, run: MpeRun, *, title: str, footer: str) -> Path:
    res = run.result
    fig = plt.figure(figsize=(WIDTH_PX / DPI, HEIGHT_PX / DPI), dpi=DPI)
    ax = fig.add_axes((0.2, 0.15, 0.44, 0.72))
    box = fig.add_axes((0.71, 0.13, 0.28, 0.76))
    box.axis("off")
    bars = [c for c in res.checks if c.detail.get("key") in ("exposure", "exposure_sum")]
    labels = [c.label.removeprefix("Exposure ratio: ") for c in bars]
    finite = [c.value for c in bars if c.value is not None]
    top = max([1.25, *(v * 1.15 for v in finite)])
    for k, c in enumerate(bars):
        st = status(c)
        v = c.value
        if v is None:
            w = top if st == "FAIL" else 0.0
            ax.barh(
                k,
                w or top,
                color=COLORS[st],
                alpha=0.25 if st == "N/A" else 0.9,
                hatch="//" if st == "N/A" else None,
                edgecolor="white",
                height=0.55,
            )
            text = "∞: no P_th (FAIL)" if st == "FAIL" else "N/A: duty cycle not given"
            ax.text(top * 0.02, k, text, va="center", fontsize=7.5, color=INK)
            continue
        ax.barh(k, v, color=COLORS[st], height=0.55 if c.detail["key"] == "exposure" else 0.7)
        ax.text(v + top * 0.01, k, f"{v:.4f}  {st}", va="center", fontsize=7.5, color=INK)
    ax.axvline(1.0, color=COLORS["limit"], linestyle="--", linewidth=1.5)
    ax.text(1.0, -0.75, " limit 1.0", color=COLORS["limit"], fontsize=7.5, va="bottom")
    ax.set_yticks(range(len(bars)), labels, fontsize=8, color=INK)
    if bars:
        ax.get_yticklabels()[-1].set_weight("bold")
        ax.axhline(len(bars) - 1.5, color="#b9b7b0", linewidth=0.8)
    ax.set_ylim(len(bars) - 0.5, -1)
    ax.set_xlim(0, top)
    ax.grid(axis="x", color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    basis = (
        "power density / MPE limit (§1.1310)"
        if run.cfg.mode == "mobile"
        else "available power / P_th (§1.1307(b)(3)), or SAR / 1.6 W/kg"
    )
    ax.set_xlabel(f"Exposure ratio: {basis}", fontsize=8, color=MUTED)
    ax.set_title(
        f"{run.cfg.mode.capitalize()} use at {run.cfg.separation_cm:g} cm",
        fontsize=9,
        color=INK,
        loc="left",
    )
    _finish(fig, box, res, path, title=title, footer=footer)
    return path


# -------------------------------------------------------------------------------------------- plan
PATH_COLOR = {"ok": COLORS["PASS"], "chg": COLORS["FAIL"], "full": "#d98a00"}


def plot_plan(path: Path, run: PlanRun, *, title: str, footer: str) -> Path:
    p = run.plan
    res = run.result
    cols = [
        ("#", 3),
        ("Test", 26),
        ("Applies to", 22),
        ("Configuration", 52),
        ("Rule / guidance", 30),
        ("Who", 18),
    ]
    x0 = [0.0]
    total = sum(w for _, w in cols)
    for _, w in cols[:-1]:
        x0.append(x0[-1] + w / total)

    def wrap(s: str, w: int) -> list[str]:
        return textwrap.wrap(s, w) or [""]

    rows = [[str(k + 1), r.test, r.applies, r.config, r.rule, r.who] for k, r in enumerate(p.rows)]
    wrapped = [[wrap(cell, w) for cell, (_, w) in zip(row, cols, strict=True)] for row in rows]
    path_lines = [(x.n, x.label, " ".join(x.why), x.kind) for x in p.paths]
    failed = [c for c in res.checks if c.passed is False]
    lh = 0.155  # inches per text line
    n_lines = sum(max(len(c) for c in row) for row in wrapped) + len(wrapped) * 0.6
    n_lines += sum(len(wrap(w, 100)) for _, _, w, _ in path_lines) + len(path_lines) * 0.5
    n_lines += 8 + len(failed)
    height = max(HEIGHT_PX / DPI, n_lines * lh + 1.6)
    fig = plt.figure(figsize=(WIDTH_PX / DPI, height), dpi=DPI)
    ax = fig.add_axes((0.04, 0.6 / height, 0.92, 1 - 1.25 / height))
    ax.axis("off")
    ax.set_xlim(0, 1)
    ax.set_ylim(n_lines * lh, 0)
    y = 0.0

    def text(x: float, y: float, s: str, **kw: object) -> None:
        ax.text(x, y, s, va="top", fontsize=kw.pop("fontsize", 7), color=kw.pop("color", INK), **kw)  # type: ignore[arg-type]

    exp = p.exp
    head = (
        f"{run.cfg.product or 'Product'}: {run.cfg.use} use, "
        f"{run.cfg.separation_cm:g} cm to people, "
        f"antennas {run.cfg.antenna_spacing_cm:g} cm apart"
        + (" (co-located)" if p.coloc else "")
        + (", mains powered" if run.cfg.mains else ", not mains powered")
        + (f"; exposure sum {exp.sum:.4f}" if exp is not None and math.isfinite(exp.sum) else "")
    )
    text(0, y, head, fontsize=8.5, weight="bold")
    y += 1.6 * lh
    text(0, y, "Certification path", fontsize=8, weight="bold")
    y += 1.2 * lh
    for n, label, why, kind in path_lines:
        text(0, y, n, weight="bold")
        text(0.17, y, label, color=PATH_COLOR[kind], weight="bold")
        ls = wrap(why, 100)
        for j, s in enumerate(ls):
            text(0.47, y + j * lh, s, color=MUTED, fontsize=6.5)
        y += (len(ls) + 0.5) * lh
    y += 0.5 * lh
    if failed:
        text(0, y, "Failed checks", fontsize=8, weight="bold", color=COLORS["FAIL"])
        y += 1.2 * lh
        for c in failed:
            v = (
                ""
                if c.value is None
                else f" ({c.value:.2f} {c.unit} vs {c.limit:.2f})".replace(" ratio", "")
            )
            text(0.0, y, f"FAIL  {c.label}{v}{': ' + c.note if c.note else ''}", fontsize=6.5)
            y += lh
        y += 0.5 * lh
    text(0, y, "Test matrix", fontsize=8, weight="bold")
    y += 1.3 * lh
    for (name, _), x in zip(cols, x0, strict=True):
        text(x, y, name, weight="bold", color=MUTED)
    y += 1.2 * lh
    ax.plot([0, 1], [y - 0.3 * lh, y - 0.3 * lh], color="#b9b7b0", linewidth=0.8)
    for row in wrapped:
        h = max(len(c) for c in row)
        for cell, x in zip(row, x0, strict=True):
            for j, s in enumerate(cell):
                text(x, y + j * lh, s, fontsize=6.5)
        y += (h + 0.6) * lh
        ax.plot([0, 1], [y - 0.4 * lh, y - 0.4 * lh], color=GRID, linewidth=0.6)
    fig.suptitle(
        f"{title} — {res.verdict}",
        fontsize=12,
        weight="bold",
        color=COLORS[res.verdict],
        x=0.04,
        ha="left",
        y=1 - 0.25 / height,
    )
    fig.text(0.04, 0.3 / height, footer, fontsize=6.5, color=MUTED)
    fig.text(0.04, 0.12 / height, DISCLAIMER, fontsize=6.5, color=CLEAR)
    fig.savefig(path, dpi=DPI)
    plt.close(fig)
    return path
