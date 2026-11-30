"""VNA sweep exports used as the reference offset (cable + attenuator loss).

Format: CSV with a header row `freq_MHz,S11_dB,S21_dB,S12_dB,S22_dB` (column order free; blank lines
and lines starting with `#` are ignored). The offset added to an analyzer trace is −S21 in dB,
linearly interpolated (in dB) at the requested frequency.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from pathlib import Path

import numpy as np

FREQ_COL = "freq_MHz"
DEFAULT_COL = "S21_dB"


class VnaError(ValueError):
    """Unusable VNA file, missing column, or a frequency outside the sweep."""


@dataclass(frozen=True)
class VnaSweep:
    path: Path
    column: str
    f_mhz: np.ndarray  # strictly increasing
    db: np.ndarray

    def interp_db(self, f_mhz: float) -> float:
        """Column value at f_mhz, linearly interpolated; error outside the sweep."""
        lo, hi = float(self.f_mhz[0]), float(self.f_mhz[-1])
        if not lo <= f_mhz <= hi:
            raise VnaError(
                f"{f_mhz:.3f} MHz is outside the VNA sweep {lo:g}–{hi:g} MHz in {self.path.name}"
            )
        return float(np.interp(f_mhz, self.f_mhz, self.db))

    def offset_db(self, f_mhz: float) -> float:
        """Reference offset to add to the trace: −(column value) at f_mhz."""
        return -self.interp_db(f_mhz)


def load_sweep(path: Path, column: str = DEFAULT_COL) -> VnaSweep:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as e:
        raise VnaError(f"cannot read VNA file {path}: {e}") from e
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines:
        raise VnaError(f"{path.name}: empty VNA file")
    reader = csv.DictReader(io.StringIO("\n".join(lines)))
    fields = [h.strip() for h in (reader.fieldnames or [])]
    reader.fieldnames = fields
    for col in (FREQ_COL, column):
        if col not in fields:
            raise VnaError(
                f"{path.name}: column {col!r} not found (columns: {', '.join(fields) or 'none'})"
            )
    f: list[float] = []
    v: list[float] = []
    for i, row in enumerate(reader, start=2):
        try:
            f.append(float(row[FREQ_COL]))
            v.append(float(row[column]))
        except (TypeError, ValueError) as e:
            raise VnaError(f"{path.name}: line {i}: not a number ({e})") from e
    if len(f) < 2:
        raise VnaError(f"{path.name}: need at least 2 sweep points")
    order = np.argsort(f, kind="stable")
    fa, va = np.asarray(f)[order], np.asarray(v)[order]
    if np.any(np.diff(fa) <= 0):
        raise VnaError(f"{path.name}: duplicate frequencies in the sweep")
    if not (np.all(np.isfinite(fa)) and np.all(np.isfinite(va))):
        raise VnaError(f"{path.name}: non-finite values in the sweep")
    return VnaSweep(path=path, column=column, f_mhz=fa, db=va)
