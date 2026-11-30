"""Dashboard settings: the results root (shared with the CLI) and the upload limit."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from rfcomp.reports import run_outputs as ro

ENV_ROOT = "RFCOMP_RESULTS"
DEFAULT_MAX_UPLOAD_MB = 50.0


@dataclass(frozen=True)
class WebSettings:
    root: Path
    max_upload_bytes: int = int(DEFAULT_MAX_UPLOAD_MB * 1024 * 1024)

    @classmethod
    def from_env(
        cls, out: Path | str | None = None, max_upload_mb: float = DEFAULT_MAX_UPLOAD_MB
    ) -> WebSettings:
        """Root from `out`, else $RFCOMP_RESULTS, else ~/rfcomp-results; created if missing."""
        env = os.environ.get(ENV_ROOT, "").strip()
        root = ro.resolve_root(out if out is not None else (env or None))
        return cls(root=root.resolve(), max_upload_bytes=int(max_upload_mb * 1024 * 1024))
