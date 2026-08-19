"""
dashboard/fmt.py
================
Pure formatting helpers and the strategy registry shared by every page.

Nothing here imports Streamlit, so it is cheap to import and easy to test.
"""
from __future__ import annotations

import math
import platform
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

_IS_WIN = platform.system() == "Windows"


def datefmt(fmt: str) -> str:
    """Replace %-d with %#d on Windows for cross-platform strftime."""
    if _IS_WIN:
        return fmt.replace("%-", "%#")
    return fmt

from dashboard.styles import OTHER_COLOR, STRATEGY_COLORS

EM_DASH = "—"


# -- Strategy registry ------------------------------------------------------------

@dataclass(frozen=True)
class Strategy:
    key: str        # value stored in the database / emitted by scanners
    code: str       # short code used in tables
    name: str       # human label
    rule: str       # the no-arbitrage identity being tested
    trade: str      # what the arb trade is
    executable: bool  # can a resting-book version of it exist on Kalshi?

    @property
    def color(self) -> str:
        return STRATEGY_COLORS.get(self.key, OTHER_COLOR)


STRATEGIES: dict[str, Strategy] = {
    s.key: s for s in (
        Strategy(
            "yes_no_complement", "CMP", "Complement",
            "YES ask + NO ask ≥ $1.00 on one contract",
            "Buy YES and NO on the same contract for under $1",
            executable=False,
        ),
        Strategy(
            "collectively_exhaustive", "CE", "Collectively exhaustive",
            "Σ YES asks ≥ $1.00 when exactly one outcome must win",
            "Buy YES on every outcome of an exhaustive event",
            executable=True,
        ),
        Strategy(
            "mutually_exclusive", "ME", "Mutually exclusive",
            "Σ NO asks ≥ (n − 1) × $1.00 when at most one outcome can win",
            "Buy NO on every outcome of a mutually exclusive event",
            executable=True,
        ),
        Strategy(
            "threshold_order", "TH", "Threshold ladder",
            "P(X > k₁) ≥ P(X > k₂) whenever k₁ < k₂",
            "Buy YES on the lower strike, NO on the higher strike",
            executable=True,
        ),
        Strategy(
            "superset", "SUP", "Superset / subset",
            "P(A) ≥ P(B) whenever B implies A",
            "Buy YES on the superset, NO on the subset",
            executable=True,
        ),
    )
}

# Display order: the four executable strategies first, complement last.
STRATEGY_ORDER = [
    "collectively_exhaustive", "mutually_exclusive", "threshold_order",
    "superset", "yes_no_complement",
]

_ALIASES = {
    "ce": "collectively_exhaustive", "me": "mutually_exclusive",
    "th": "threshold_order", "threshold": "threshold_order",
    "ync": "yes_no_complement", "complement": "yes_no_complement",
    "sup": "superset", "ss": "superset", "nested": "superset",
}


def strategy(key: Any) -> Strategy:
    """Look up a strategy by key, code or alias. Unknown keys get a generic entry."""
    k = str(key or "").strip()
    if k in STRATEGIES:
        return STRATEGIES[k]
    alias = _ALIASES.get(k.lower())
    if alias:
        return STRATEGIES[alias]
    label = k.replace("_", " ").capitalize() if k else "Unknown"
    return Strategy(k, k.upper()[:4] or "?", label, "", "", executable=False)


def strategy_name(key: Any) -> str:
    return strategy(key).name


def strategy_code(key: Any) -> str:
    return strategy(key).code


# -- Numbers ------------------------------------------------------------------------

def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) or math.isinf(f) else f


def cents(v: Any, signed: bool = False, digits: int = 1) -> str:
    """Format a value already in cents: 2.5 -> '2.5¢', signed -> '+2.5¢'."""
    f = _num(v)
    if f is None:
        return EM_DASH
    s = f"{f:+.{digits}f}" if signed else f"{f:.{digits}f}"
    return s.replace("-", "−") + "¢"


def dollars_to_cents(v: Any, digits: int = 1) -> str:
    """Format a dollar price as cents: 0.455 -> '45.5¢'."""
    f = _num(v)
    return EM_DASH if f is None else cents(f * 100, digits=digits)


def pct(v: Any, digits: int = 1, signed: bool = False) -> str:
    """Format a fraction as a percent: 0.123 -> '12.3%'."""
    f = _num(v)
    if f is None:
        return EM_DASH
    s = f"{f * 100:+.{digits}f}" if signed else f"{f * 100:.{digits}f}"
    return s.replace("-", "−") + "%"


def pp(v: Any, digits: int = 1) -> str:
    """Format a probability difference as signed percentage points: 0.052 -> '+5.2 pp'."""
    f = _num(v)
    if f is None:
        return EM_DASH
    return f"{f * 100:+.{digits}f}".replace("-", "−") + " pp"


def integer(v: Any) -> str:
    f = _num(v)
    return EM_DASH if f is None else f"{int(round(f)):,}"


def compact(v: Any) -> str:
    """12_345 -> '12.3k', 2_100_000 -> '2.1M'."""
    f = _num(v)
    if f is None:
        return EM_DASH
    a = abs(f)
    for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if a >= div:
            return f"{f / div:.1f}{suf}"
    return f"{int(round(f)):,}"


def plural(n: Any, word: str, plural_word: Optional[str] = None) -> str:
    """'1 event', '3 events', '1,204 events'."""
    f = _num(n)
    if f is None:
        return f"{EM_DASH} {plural_word or word + 's'}"
    k = int(round(f))
    return f"{k:,} {word if k == 1 else (plural_word or word + 's')}"


def rate(v: Any, unit: str = "/s") -> str:
    f = _num(v)
    if f is None:
        return EM_DASH
    return f"{f:,.0f}{unit}" if f >= 10 else f"{f:.1f}{unit}"


# -- Time ------------------------------------------------------------------------------

def to_ts(value: Any) -> Optional[float]:
    """Best-effort conversion of a datetime / ISO string / epoch to a unix timestamp."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        f = _num(value)
        return f if f and f > 0 else None
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    if hasattr(value, "to_pydatetime"):
        try:
            return to_ts(value.to_pydatetime())
        except Exception:
            return None
    s = str(value).strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return to_ts(dt)


def age(seconds: Any) -> str:
    """Compact age: 42 -> '42s', 125 -> '2m', 7300 -> '2h', 200000 -> '2d'."""
    f = _num(seconds)
    if f is None or f < 0:
        return EM_DASH
    if f < 60:
        return f"{int(f)}s"
    if f < 3600:
        return f"{int(f // 60)}m"
    if f < 86400:
        return f"{int(f // 3600)}h"
    return f"{int(f // 86400)}d"


def ago(ts: Any, now: Optional[float] = None) -> str:
    """'3m ago' for recent times, 'Nov 2' for anything older than a week."""
    t = to_ts(ts)
    if t is None:
        return EM_DASH
    now = time.time() if now is None else now
    delta = now - t
    if delta < 0:
        return "just now"
    if delta < 7 * 86400:
        return "just now" if delta < 5 else f"{age(delta)} ago"
    return datetime.fromtimestamp(t, tz=timezone.utc).strftime(datefmt("%b %-d, %Y"))


def utc_time(ts: Any, with_date: bool = True) -> str:
    t = to_ts(ts)
    if t is None:
        return EM_DASH
    fmt = datefmt("%b %-d %H:%M UTC") if with_date else "%H:%M:%S UTC"
    return datetime.fromtimestamp(t, tz=timezone.utc).strftime(fmt)


def duration(seconds: Any) -> str:
    """Human duration: 95 -> '1m 35s', 7322 -> '2h 2m', 190000 -> '2d 4h'."""
    f = _num(seconds)
    if f is None or f < 0:
        return EM_DASH
    s = int(f)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m {s % 60}s"
    if s < 86400:
        return f"{s // 3600}h {(s % 3600) // 60}m"
    return f"{s // 86400}d {(s % 86400) // 3600}h"


# -- Tickers ------------------------------------------------------------------------------

def event_of(ticker: Any) -> str:
    """Event ticker for a market ticker: 'KXFED-26DEC-T3.75' -> 'KXFED-26DEC'.

    Multi-leg tickers ('A / B') and '(n legs)' suffixes resolve to their first leg's event.
    """
    t = str(ticker or "").split(" / ")[0].split(" (")[0].strip()
    parts = t.split("-")
    return "-".join(parts[:2]) if len(parts) >= 3 else t


def series_of(ticker: Any) -> str:
    return str(ticker or "").split("-")[0].strip()


def kalshi_url(ticker: Any) -> str:
    """Link to the Kalshi market page for a series (Kalshi resolves the rest)."""
    s = series_of(ticker).lower()
    return f"https://kalshi.com/markets/{s}" if s else "https://kalshi.com/markets"
