"""core/units.py uses scalar libm (math), not numpy, and keeps JS Math semantics at the edges."""

from __future__ import annotations

import ast
import math
from pathlib import Path

import numpy as np
import pytest

from rfcomp.core import units


def test_units_does_not_use_numpy() -> None:
    tree = ast.parse(Path(units.__file__).read_text(encoding="utf-8"))
    imported = {
        a.name.split(".")[0]
        for n in ast.walk(tree)
        if isinstance(n, ast.Import | ast.ImportFrom)
        for a in (n.names if isinstance(n, ast.Import) else [ast.alias(n.module or "")])
    }
    assert "numpy" not in imported


@pytest.mark.parametrize(
    ("x", "expected"),
    [(0.0, -math.inf), (-0.0, -math.inf), (math.inf, math.inf), (1000.0, 3.0)],
)
def test_log10_js_semantics(x: float, expected: float) -> None:
    assert units._log10(x) == expected


@pytest.mark.parametrize("x", [-1.0, -math.inf, math.nan])
def test_log10_nan(x: float) -> None:
    assert math.isnan(units._log10(x))


def test_pow10_js_semantics() -> None:
    assert units._pow10(400.0) == math.inf  # overflow → Infinity, no exception
    assert units._pow10(-math.inf) == 0.0 and units._pow10(math.inf) == math.inf
    assert math.isnan(units._pow10(math.nan))
    assert units.dbm_to_mw(-math.inf) == 0.0 and units.mw_to_dbm(0.0) == -math.inf


def test_results_are_python_floats_from_libm() -> None:
    for v in (np.float64(-13.37), -13.37, 7):
        mw = units.dbm_to_mw(v)
        assert type(mw) is float and mw == math.pow(10.0, float(v) / 10)
        assert type(units.mw_to_dbm(mw)) is float
    assert units.sum_dbm([]) == -math.inf
    assert units.sum_dbm([-10.0, -10.0]) == 10 * math.log10(0.2)
