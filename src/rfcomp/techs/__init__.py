"""rfcomp.techs: one module per technology, each exposing `evaluate(trace, cfg) -> Result`."""

from __future__ import annotations

from collections.abc import Callable

from rfcomp.core.result import Result
from rfcomp.techs import cbrs, halow, lte, unii, wifi24

REGISTRY: dict[str, Callable[..., Result]] = {
    "halow": halow.evaluate,
    "cbrs": cbrs.evaluate,
    "lte": lte.evaluate,
    "wifi24": wifi24.evaluate,
    "unii": unii.evaluate,
}

#: limits section whose file's `meta.review` flag drives the "In RF review" banner
REVIEW_SECTION: dict[str, str] = {
    "halow": "ism900",
    "cbrs": "cbrs",
    "wifi24": "wifi24",
    "unii": "unii",
    "lte": "lte",
}

__all__ = ["REGISTRY", "REVIEW_SECTION", "cbrs", "halow", "lte", "unii", "wifi24"]
