"""Rebuild the Wi-Fi golden traces exactly as the capture scripts built them.

`traces.json` stores page simulations as arrays and injected traces as specs. The JS builders use
the same float operations in the same order as here, so the rebuilt arrays match the page's bit for
bit; callers check that against the case's SHA-256 (Float64 little-endian, f then a).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np

from rfcomp.core.trace import Trace

GOLDEN = Path(__file__).parent / "golden"


def load(tech: str, name: str) -> dict:
    return json.loads((GOLDEN / tech / name).read_text(encoding="utf-8"))


def build(spec: dict) -> tuple[np.ndarray, np.ndarray]:
    """f (MHz) and a (dBm) for one traces.json entry."""
    if spec["kind"] == "sim":
        return np.array(spec["f"], dtype=np.float64), np.array(spec["a"], dtype=np.float64)
    n = (spec["stopK"] - spec["startK"]) // spec["stepK"] + 1
    f = np.empty(n)
    a = np.empty(n)
    for i in range(n):
        k = spec["startK"] + spec["stepK"] * i
        f[i] = (k * 1000) * 1e-6 if spec.get("unitsHz") else k / 1000
        if spec["kind"] == "trapezoid":
            lv = max(
                spec["top"]
                - max(abs(k - spec["centerK"]) - spec["halfFlatK"], 0) * spec["slopeDbPerK"],
                spec["floor"],
            )
        else:
            lv = spec["floor"]
            for r in spec.get("ramps", []):
                lv = max(
                    lv,
                    r["peak"] - r["slopeDbPerK"] * max(0, abs(k - r["centerK"]) - r["flatK"] / 2),
                )
            for s in spec["segments"]:
                if s["fromK"] <= k <= s["toK"]:
                    lv = s["level"]
        a[i] = lv
    return f, a


def sha256(f: np.ndarray, a: np.ndarray) -> str:
    h = hashlib.sha256()
    h.update(np.ascontiguousarray(f, dtype="<f8").tobytes())
    h.update(np.ascontiguousarray(a, dtype="<f8").tobytes())
    return h.hexdigest()


def trace(traces: dict, key: str, rbw: float, offset: float = 0.0) -> Trace:
    f, a = build(traces[key])
    if offset:
        a = a + offset  # the page's parseTrace: a = value + offset
    return Trace(f=f, a=a, rbw=rbw)


def to_csv(f: np.ndarray, a: np.ndarray) -> str:
    """Text a page or rfcomp can parse back to the same floats (repr round-trips)."""
    return "\n".join(f"{x!r},{y!r}" for x, y in zip(f.tolist(), a.tolist(), strict=True))
