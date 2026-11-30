"""Mask value labels: a near-edge window that is a fraction of the EBW is named as such."""

from __future__ import annotations

import pytest

from rfcomp.core.result import Check
from rfcomp.reports.console import cells


def mask(window_hz: float, in_window: bool, frac: float | None, near_hz: float, floor_hz=1000.0):
    return Check(
        label="Emission mask",
        value=-20.0,
        limit=-13.0,
        margin=7.0,
        passed=True,
        cite="47 CFR §96.41(e)",
        unit="dBm",
        sense="max",
        detail={
            "key": "mask",
            "windowHz": window_hz,
            "limitInWindow": in_window,
            "nearWindowHz": near_hz,
            "nearEbwFrac": frac,
            "nearMinRbwHz": floor_hz if frac else None,
        },
    )


@pytest.mark.parametrize(
    ("check", "value", "limit"),
    [
        # CBRS near edge: per-MHz limit judged in the 1 % EBW window
        (
            mask(100_150.0, False, 0.01, 100_150.0),
            "-20.00 dBm in 100.2 kHz (1% EBW window)",
            "-13.00 dBm/MHz",
        ),
        # CBRS beyond the near-edge zone: 1 MHz window, unchanged
        (mask(1e6, False, 0.01, 100_150.0), "-20.00 dBm/1 MHz", "-13.00 dBm/MHz"),
        # LTE PCS/AWS near edge: limit stated in the window
        (
            mask(200_128.0, True, 0.01, 200_128.0),
            "-20.00 dBm in 200.1 kHz (1% EBW window)",
            "-13.00 dBm/200.1 kHz",
        ),
        # LTE 700 MHz bands: fixed 30 kHz near-edge window, not an EBW fraction
        (mask(30_000.0, True, None, 30_000.0), "-20.00 dBm/30 kHz", "-13.00 dBm/30 kHz"),
        # EBW so narrow that the 1 kHz floor sets the window
        (
            mask(1000.0, True, 0.01, 1000.0),
            "-20.00 dBm in 1 kHz (1% EBW window, 1 kHz floor)",
            "-13.00 dBm/1 kHz",
        ),
    ],
)
def test_mask_value_label(check: Check, value: str, limit: str) -> None:
    v, lim, _ = cells(check)
    assert (v, lim) == (value, limit)


def test_public_safety_mask_label_unchanged() -> None:
    c = mask(6250.0, True, 0.01, 6250.0).model_copy(
        update={"detail": {"key": "mask_ps", "windowHz": 6250.0, "limitInWindow": True}}
    )
    assert cells(c)[0] == "-20.00 dBm/6.25 kHz"
