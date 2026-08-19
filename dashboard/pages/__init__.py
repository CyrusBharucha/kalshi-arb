"""dashboard/pages: one module per page, each exposing render().

Modules are imported lazily (on first attribute access) so opening one page
does not import the other five.
"""
from __future__ import annotations

import importlib
from typing import Any

__all__ = [
    "p01_overview",
    "p02_live_arb",
    "p03_findings",
    "p05_canadian",
    "p07_cross_asset",
]


def __getattr__(name: str) -> Any:
    if name in __all__:
        return importlib.import_module(f"{__name__}.{name}")
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
