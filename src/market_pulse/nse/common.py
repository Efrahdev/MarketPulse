"""Shared helpers for the strategy scripts: config, paths, logging."""
from __future__ import annotations

import json

from . import settings as S

_VERBOSE = True


def cfg() -> dict:
    """The strategy config, with every '_note' key removed."""
    def clean(x):
        if isinstance(x, dict):
            return {k: clean(v) for k, v in x.items() if not k.startswith("_")}
        return x
    return clean(json.loads(S.path("strategy_config").read_text(encoding="utf-8")))


def log(msg: str) -> None:
    if _VERBOSE:
        S.progress("  " + msg)
