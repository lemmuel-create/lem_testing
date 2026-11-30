"""Harmonics and intermodulation products (legacy RF.coloc combo, overlap, products).

Each product is flagged against §15.205 restricted bands and the host's receive bands
(including GNSS); Part 15 products are cut at the §15.33 search limit. Band data comes from
rfcomp.limits.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace

from rfcomp.coloc.radios import (
    Radio,
    containment_checks,
    is_licensed,
    radio_name,
    techs,
    tx_range,
)
from rfcomp.core.result import Check, Result
from rfcomp.core.units import js_str, js_to_fixed
from rfcomp.limits import load as load_limits

Range = tuple[float, float]

#: (a, b, order) for a·f1 + b·f2; 5th order terms are optional.
IM_TERMS: tuple[tuple[int, int, int], ...] = (
    (1, 1, 2),
    (1, -1, 2),
    (2, -1, 3),
    (-1, 2, 3),
    (2, 1, 3),
    (1, 2, 3),
)
IM5_TERMS: tuple[tuple[int, int, int], ...] = ((3, -2, 5), (-2, 3, 5))


@dataclass(frozen=True)
class RxHit:
    lo: float
    hi: float
    n: str
    i: int


@dataclass(frozen=True)
class Product:
    label: str
    order: int
    kind: str
    rng: Range
    srcs: tuple[int, ...]
    restricted: tuple[Range, ...] = ()
    rx: tuple[RxHit, ...] = ()
    licensed: bool = False
    sev: int = 0  # 2 restricted, 1 receiver, 0 clear
    clipped: bool | None = field(default=None)


def rx_bands_of(r: Radio) -> list[tuple[float, float, str]]:
    """The radio's receive bands; a GNSS row may name the ones it uses (`rxBands`, e.g. ['L1'])."""
    bands = techs()[r.tech].rx
    names = getattr(r, "rxBands", None)
    if not names:
        return list(bands)
    prefix = "GNSS "
    return [b for b in bands if b[2].removeprefix(prefix) in names]


def combo(a: float, r1: Sequence[float], b: float = 0, r2: Sequence[float] | None = None) -> Range:
    """Range of a·f1 + b·f2 over f1 ∈ r1, f2 ∈ r2 (r2 optional), folded to positive frequency."""

    def pick(c: float, r: Sequence[float], want_lo: bool) -> float:
        return c * r[0] if (c >= 0) == want_lo else c * r[1]

    lo = pick(a, r1, True) + (pick(b, r2, True) if r2 is not None else 0)
    hi = pick(a, r1, False) + (pick(b, r2, False) if r2 is not None else 0)
    if hi < 0:
        lo, hi = -hi, -lo
    elif lo < 0:
        lo, hi = 0, max(-lo, hi)
    return (lo, hi)


def overlap(p: Sequence[float], b: Sequence[float]) -> bool:
    return p[0] <= b[1] and p[1] >= b[0]


def _term(c: int, name: str) -> str:
    return ("" if abs(c) == 1 else f"{abs(c)}·") + f"f({name})"


def products(radios: list[Radio], hmax: int | None = None, im5: bool = False) -> list[Product]:
    """Harmonics (2..hmax) and 2nd/3rd (+ optional 5th) order IM products of all TX radios."""
    fcc = load_limits().fcc
    if hmax is None:
        hmax = fcc["measurementRange"]["harmonics"]
    names = [radio_name(radios, r, i) for i, r in enumerate(radios)]
    tx = [(i, rng) for i, r in enumerate(radios) if (rng := tx_range(r)) is not None]

    raw: list[Product] = []
    for i, rng in tx:
        for n in range(2, hmax + 1):
            raw.append(Product(f"{n}·f({names[i]})", n, "Harmonic", combo(n, rng), (i,)))
    terms = IM_TERMS + (IM5_TERMS if im5 else ())
    for x in range(len(tx)):
        for y in range(x + 1, len(tx)):
            (ia, ra), (ib, rb) = tx[x], tx[y]
            for a, b, order in terms:
                if a > 0:
                    sign = "+" if b > 0 else "−"
                    label = f"{_term(a, names[ia])} {sign} {_term(b, names[ib])}"
                else:
                    label = f"{_term(b, names[ib])} − {_term(a, names[ia])}"
                kind = (
                    "2nd-order IM"
                    if order == 2
                    else "3rd-order IM"
                    if order == 3
                    else "5th-order IM"
                )
                raw.append(Product(label, order, kind, combo(a, ra, b, rb), (ia, ib)))

    rx_bands = [RxHit(lo, hi, n, i) for i, r in enumerate(radios) for (lo, hi, n) in rx_bands_of(r)]
    restricted_bands: list[Range] = [(b[0], b[1]) for b in fcc["restrictedBands15205"]["mhz"]]
    cap = fcc["measurementRange"]["part15MaxMHz"]

    flagged: list[Product] = []
    for p in raw:
        restricted = tuple(b for b in restricted_bands if overlap(p.rng, b))
        hits = [
            b
            for b in rx_bands
            if overlap(p.rng, (b.lo, b.hi))
            and not (len(p.srcs) == 1 and p.srcs[0] == b.i and p.kind != "Harmonic")
        ]
        rx: list[RxHit] = []
        for b in hits:
            if all(c.n != b.n for c in rx):
                rx.append(b)
        sev = 2 if restricted else 1 if rx else 0
        lic = any(is_licensed(radios[i]) for i in p.srcs)
        flagged.append(replace(p, restricted=restricted, rx=tuple(rx), licensed=lic, sev=sev))

    flagged.sort(key=lambda p: (-p.sev, p.order, p.rng[0]))

    def licensed_only(p: Product) -> bool:
        return all(is_licensed(radios[i]) for i in p.srcs)

    out: list[Product] = []
    for p in flagged:
        if not (p.rng[1] >= 30 and (licensed_only(p) or p.rng[0] <= cap)):
            continue
        out.append(
            p
            if licensed_only(p) or p.rng[1] <= cap
            else replace(p, rng=(p.rng[0], cap), clipped=True)
        )
    return out


# ---------------------------------------------------------------------------------------------
# Page-level port of legacy tools/coloc-im: "lands in", severity and test-action text, and the
# checks rfcomp judges. Every number in the text comes from rfcomp.limits.
# ---------------------------------------------------------------------------------------------

SEVERITY = {2: "FCC restricted", 1: "Desense", 0: "Clear"}
PAGE_SEVERITY = {2: "FCC: restricted", 1: "Desense", 0: "Clear"}


def _minus(x: float) -> str:
    """A level with the typographic minus the pages use (−13)."""
    return ("−" if x < 0 else "") + js_str(abs(x))


def lands_in(p: Product) -> str:
    """Restricted bands and receivers the product lands in (the page's landsIn)."""
    parts = [f"Restricted {js_str(b[0])}–{js_str(b[1])}" for b in p.restricted]
    parts += [f"{b.n} receiver" for b in p.rx]
    return "; ".join(parts) or "—"


def fmt_range(r: Range) -> str:
    """The page's fmtR: one value for a range narrower than 0.05 MHz, else lo–hi (1 decimal)."""
    if r[1] - r[0] < 0.05:
        return js_to_fixed(r[0], 1)
    return f"{js_to_fixed(r[0], 1)}–{js_to_fixed(r[1], 1)}"


def _base_action(p: Product) -> str:
    both = len(p.srcs) > 1
    if p.sev == 2:
        if both:
            g = load_limits().fcc["generalLimits15209"]
            lim = g["above960MHz"]
            return (
                "Radiated spurious with both radios transmitting at max power on these channels; "
                f"compare with §15.209 ({js_str(lim['avgDbuvPerM'])} dBµV/m avg, "
                f"{js_str(lim['peakDbuvPerM'])} peak at {js_str(g['distanceM'])} m)."
            )
        return (
            "Covered by this radio’s own spurious test; re-verify radiated in the host with the "
            "final antenna."
        )
    if p.sev == 1:
        who = "both aggressors" if both else "the aggressor"
        rx = ", ".join(b.n for b in p.rx)
        return f"Desense check: measure {rx} sensitivity with {who} transmitting."
    return "No action unless levels are high."


def action(p: Product) -> str:
    """The page's test action for a product."""
    a = _base_action(p)
    if p.licensed and p.sev:
        fcc = load_limits().fcc
        lte = fcc["lte"]["mask"]["absDbm"]
        cb = fcc["cbrs"]["mask"]
        far = cb["farDbmPerMHz"]
        add = min(x["dbmPerMHz"] for x in cb["additional"])
        a += (
            f" LTE/CBRS source: also check the {_minus(lte)} dBm mask "
            f"(Part 96: {_minus(far)}/{_minus(add)} dBm/MHz)."
        )
    return a


def level_15209(lo: float, hi: float) -> str:
    """The §15.209 level (and detector) that applies in a restricted band lo–hi MHz, at 3 m."""
    lim = load_limits()
    g = lim.fcc["generalLimits15209"]
    fs = lim.field_strength_15209
    qp_to = fs.quasiPeakToMHz
    if lo < 960:
        seg = next(x for x in fs.belowMHz960 if x.loMHz <= lo < x.hiMHz or lo < x.loMHz)
        db = 20 * math.log10(seg.uvPerM)
        return f"{js_to_fixed(db, 1)} dBµV/m quasi-peak ({js_str(seg.uvPerM)} µV/m)"
    avg, pk = js_str(g["above960MHz"]["avgDbuvPerM"]), js_str(g["above960MHz"]["peakDbuvPerM"])
    if hi <= qp_to:
        return f"{avg} dBµV/m quasi-peak"
    if lo >= qp_to:
        return f"{avg} dBµV/m average, {pk} dBµV/m peak"
    ghz = js_str(qp_to / 1000)
    return f"{avg} dBµV/m (quasi-peak to {ghz} GHz, average above; {pk} dBµV/m peak)"


def measure_note(p: Product) -> str:
    """What the lab must verify for a Part 15-sourced product in a restricted band."""
    d = js_str(load_limits().fcc["generalLimits15209"]["distanceM"])
    parts = [f"{js_str(b[0])}–{js_str(b[1])} MHz ({level_15209(b[0], b[1])})" for b in p.restricted]
    return f"Verify ≤ §15.209 level (radiated, {d} m) in {'; '.join(parts)}."


def _action_without_level(p: Product) -> str:
    """The page's action without its "compare with §15.209 (54 … at 3 m)" clause, which quotes
    the above-960 MHz level for every band; the measure note gives the band's own level."""
    return re.sub(r"; compare with §15\.209 \([^)]*\)", "", action(p))


def gnss_l1_hits(run_products: list[Product]) -> list[Product]:
    """Products that land on a GNSS L1 receive band."""
    return [p for p in run_products if any(b.n == "GNSS L1" for b in p.rx)]


def part15_source(radios: list[Radio], p: Product) -> bool:
    """At least one source is a Part 15 (unlicensed) transmitter."""
    return any(not is_licensed(radios[i]) for i in p.srcs)


def restricted_gap(p: Product) -> tuple[float, Range]:
    """Clearance (MHz) from the product to the nearest §15.205 restricted band, and that band.

    ≤ 0 means the product touches or overlaps the band (band edges are inside the band).
    """
    best: tuple[float, Range] | None = None
    for b in load_limits().fcc["restrictedBands15205"]["mhz"]:
        gap = max(b[0] - p.rng[1], p.rng[0] - b[1])
        if best is None or gap < best[0]:
            best = (gap, (b[0], b[1]))
    assert best is not None
    return best


@dataclass(frozen=True)
class ImConfig:
    harmonics: int  # highest harmonic, 2–10 (the page's selector; §15.33(a) default 10)
    im5: bool = False  # include 5th-order IM


@dataclass(frozen=True)
class ImRun:
    result: Result
    products: list[Product]
    radios: list[Radio]

    def rows(self) -> list[dict[str, object]]:
        """Products table (the page's CSV columns plus rfcomp's judgement)."""
        out: list[dict[str, object]] = []
        for p in self.products:
            p15 = part15_source(self.radios, p)
            out.append(
                {
                    "product": p.label,
                    "order": p.order,
                    "type": p.kind,
                    "low_MHz": p.rng[0],
                    "high_MHz": p.rng[1],
                    "clipped_at_MHz": p.rng[1] if p.clipped else None,
                    "lands_in": lands_in(p),
                    "severity": SEVERITY[p.sev],
                    "sources": "; ".join(
                        radio_name(self.radios, self.radios[i], i) for i in p.srcs
                    ),
                    "part15_source": p15,
                    "to_measure": bool(p.restricted) and p15,
                    "level_15209": "; ".join(level_15209(b[0], b[1]) for b in p.restricted)
                    if p.restricted and p15
                    else None,
                    "test_action": action(p),
                }
            )
        return out


def evaluate(radios: list[Radio], cfg: ImConfig) -> ImRun:
    """Intermod and harmonic products of the radios, judged against §15.205.

    Checks: channel containment for each radio (FAIL outside the band); per product with a Part 15
    source, its clearance to the §15.205 restricted bands: PASS when clear, MEASURE when it lands
    in one (§15.205 / §15.209 limit the level, which needs a radiated measurement); INFO for
    licensed-only products, whose spurious limits are the −13 dBm masks; per product on a host
    receiver, desense (INFO).
    """
    if not 2 <= cfg.harmonics <= load_limits().fcc["measurementRange"]["harmonics"]:
        raise ValueError("harmonics must be 2–10")
    prods = products(radios, hmax=cfg.harmonics, im5=cfg.im5)
    gnss_cite = "47 CFR " + load_limits().section_meta("gnss").cite.removeprefix("47 CFR ")
    checks: list[Check] = containment_checks(radios)
    for k, p in enumerate(prods):
        gap, band = restricted_gap(p)
        names = [radio_name(radios, radios[i], i) for i in p.srcs]
        detail = {
            "key": "im_restricted",
            "product": k,
            "label": p.label,
            "kind": p.kind,
            "order": p.order,
            "loMHz": p.rng[0],
            "hiMHz": p.rng[1],
            "clipped": bool(p.clipped),
            "bandLoMHz": band[0],
            "bandHiMHz": band[1],
            "restricted": [list(b) for b in p.restricted],
            "sources": names,
        }
        hit = bool(p.restricted)
        if part15_source(radios, p) and hit:
            # §15.205 / §15.209 limit the emission's level; only a measurement can judge it
            checks.append(
                Check(
                    label=f"Restricted band: {p.label}",
                    value=gap,
                    limit=None,
                    margin=None,
                    passed=None,
                    measure=True,
                    cite="47 CFR §15.205(a); §15.209(a)",
                    unit="MHz",
                    sense="info",
                    note=f"{measure_note(p)} {_action_without_level(p)}",
                    detail={**detail, "levels": [level_15209(b[0], b[1]) for b in p.restricted]},
                )
            )
        elif part15_source(radios, p):
            checks.append(
                Check(
                    label=f"Restricted band: {p.label}",
                    value=gap,
                    limit=0.0,
                    margin=gap,
                    passed=True,
                    cite="47 CFR §15.205(a)",
                    unit="MHz",
                    sense="min",
                    detail=detail,
                )
            )
        else:
            fcc = load_limits().fcc
            checks.append(
                Check.info(
                    f"Restricted band: {p.label}",
                    gap,
                    "47 CFR §2.1053; §15.205(a) not applicable",
                    "MHz",
                    note=(
                        "Licensed sources only: §15.205 applies to Part 15 emissions. Judge it "
                        f"against the {_minus(fcc['lte']['mask']['absDbm'])} dBm mask "
                        f"(Part 96: {_minus(fcc['cbrs']['mask']['farDbmPerMHz'])} dBm/MHz) in the "
                        "radiated spurious test."
                    )
                    if hit
                    else None,
                    detail={**detail, "key": "im_restricted_licensed"},
                )
            )
        if p.rx:
            rx_gap = min(max(b.lo - p.rng[1], p.rng[0] - b.hi) for b in p.rx)
            gnss = any(b.n.startswith("GNSS ") for b in p.rx)
            checks.append(
                Check.info(
                    f"Receiver: {p.label}",
                    rx_gap,
                    gnss_cite if gnss else "Host receiver (performance, not an FCC limit)",
                    "MHz",
                    note=f"On {', '.join(b.n for b in p.rx)}. {_base_action(replace(p, sev=1))}",
                    detail={
                        **detail,
                        "key": "im_receiver",
                        "receivers": [{"name": b.n, "loMHz": b.lo, "hiMHz": b.hi} for b in p.rx],
                    },
                )
            )
    return ImRun(Result(tech="coloc-im", checks=checks), prods, radios)
