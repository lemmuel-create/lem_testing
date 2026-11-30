"""Write the Wi-Fi example traces in examples/wifi24/ and examples/unii/.

Each trace is the legacy RF Lab simulator (`rfcomp.core.trace.simulate_signal`, a bit-exact port of
rfmath.js `simulateSignal`) with the same signal shapes the legacy pages use, over a span wide
enough to cover the restricted bands the checks need. Synthetic traces, not bench measurements.

Usage:  uv run python scripts/make_wifi_examples.py
"""

from __future__ import annotations

import math
from pathlib import Path

from rfcomp.core.trace import simulate_signal

ROOT = Path(__file__).resolve().parents[1] / "examples"

# 802.11g/n/ax 20 MHz OFDM as in legacy tools/wifi-24 (occ 17 MHz, order 10, 1 dB ripple, shoulder
# width 1.45, order 3) and the 20 MHz U-NII shape from tools/wifi-unii (occ 0.85·W, order 14).
WIFI24 = {"occMHz": 17, "order": 10, "rippleDb": 1, "shoulderWidth": 1.45, "shoulderOrder": 3}
UNII20 = {"occMHz": 17, "order": 14, "rippleDb": 1, "shoulderWidth": 1.45, "shoulderOrder": 3}

EXAMPLES = [
    # (file, shape, fc, span, points, power dBm, shoulder dBc, rbw Hz, seed); described in
    # examples/README.md (a comment line with numbers in the CSV would parse as data)
    ("wifi24/wifi24_ch6_ofdm20_17dbm_pass.csv", WIFI24, 2437, (2300, 2510), 4201, 17, -38, 1e5, 6),
    (
        "wifi24/wifi24_ch11_ofdm20_22dbm_fail.csv",
        WIFI24,
        2462,
        (2300, 2510),
        4201,
        22,
        -33,
        1e5,
        11,
    ),
    ("unii/unii2c_ch100_18dbm_pass.csv", UNII20, 5500, (5340, 5740), 4001, 18, -38, 3e5, 100),
    ("unii/unii2a_ch64_23dbm_fail.csv", UNII20, 5320, (5240, 5470), 2301, 23, -30, 3e5, 64),
]


def main() -> None:
    for name, shape, fc, (lo, hi), n, pwr, sh, rbw, seed in EXAMPLES:
        o = {**shape, "fcMHz": fc, "startMHz": lo, "stopMHz": hi, "points": n, "powerDbm": pwr}
        o |= {"shoulderDbc": sh, "rbwHz": rbw, "seed": seed}
        o["noiseDbm"] = -95 + 10 * math.log10(rbw / 1e5)
        t = simulate_signal(o)
        path = ROOT / name
        lines = [f"RBW,{rbw:g}", "freq_MHz,amp_dBm"]
        lines += [f"{x:.6f},{y:.3f}" for x, y in zip(t.f.tolist(), t.a.tolist(), strict=True)]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"wrote {path.relative_to(ROOT.parent)} ({n} points)")


if __name__ == "__main__":
    main()
