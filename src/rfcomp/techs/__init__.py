"""rfcomp.techs: one module per technology, each exposing `evaluate(trace, cfg) -> Result`."""

from __future__ import annotations

from collections.abc import Callable

from rfcomp.core.result import Result
from rfcomp.techs import cbrs, halow, unii, wifi24

REGISTRY: dict[str, Callable[..., Result]] = {
    "halow": halow.evaluate,
    "cbrs": cbrs.evaluate,
    "wifi24": wifi24.evaluate,
    "unii": unii.evaluate,
}

__all__ = ["REGISTRY", "cbrs", "halow", "unii", "wifi24"]
