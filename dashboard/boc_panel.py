"""
dashboard/boc_panel.py
======================
Bank of Canada reference data for the Cross-asset page: latest policy rate,
CORRA and Government of Canada yields (Valet API, with a database fallback),
and the published schedule of rate announcements.

Pure helpers only; the page renders them with the shared components.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import logging as _logging

from dashboard.fmt import EM_DASH

_log = _logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Bank of Canada scheduled policy interest rate announcement dates (09:45 ET).
# Source: bankofcanada.ca. The 2027 schedule was published July 2026:
# https://www.bankofcanada.ca/2026/07/bank-canada-publishes-2027-schedule-policy-interest-rate-announcements-other-major-publications/
# The Bank publishes each year's dates the summer before; add 2028 then.
# ---------------------------------------------------------------------------
BOC_MEETING_DATES: List[date] = [
    date(2026, 1, 28),
    date(2026, 3, 11),
    date(2026, 4, 16),
    date(2026, 6, 4),
    date(2026, 7, 30),
    date(2026, 9, 9),
    date(2026, 10, 28),
    date(2026, 12, 9),
    date(2027, 1, 27),
    date(2027, 3, 3),
    date(2027, 4, 28),
    date(2027, 6, 2),
    date(2027, 7, 21),
    date(2027, 9, 8),
    date(2027, 10, 27),
    date(2027, 12, 8),
]


def next_boc_meeting(today: Optional[date] = None) -> Optional[Tuple[date, int]]:
    """Return (next_meeting_date, days_until) or None if the schedule is exhausted.

A meeting happening *today* returns 0 days rather than being skipped.
"""
    if today is None:
        today = datetime.now(timezone.utc).date()
    upcoming = [d for d in BOC_MEETING_DATES if d >= today]
    if not upcoming:
        return None
    nxt = min(upcoming)
    return nxt, (nxt - today).days


def fetch_boc_rates() -> Dict[str, Any]:
    """Fetch live BOC rates, returning {} on any failure (never raises)."""
    try:
        from engine.analysis.live_data import get_boc_rates
        return get_boc_rates() or {}
    except Exception as exc:  # pragma: no cover - network/import guard
        return {"error": str(exc)}


def fetch_boc_rates_with_db_fallback() -> Dict[str, Any]:
    """Like fetch_boc_rates but reads ext_market_daily when live API fails."""
    result = fetch_boc_rates()
    if result and not result.get("error"):
        return result
    # Fallback: read latest CORRA and BOC_RATE from ext_market_daily
    try:
        from engine.analysis.market_data import get_latest_prices
        prices = get_latest_prices()
        if prices:
            out: Dict[str, Any] = {"source": "ext_market_daily (cached)", "as_of": None}
            if "CORRA" in prices:
                out["corra"] = prices["CORRA"] / 100.0
            if "BOC_RATE" in prices:
                out["policy_rate"] = prices["BOC_RATE"] / 100.0
            if "CAGB_2Y" in prices:
                out["gbond_2y"] = prices["CAGB_2Y"] / 100.0
            if "CAGB_5Y" in prices:
                out["gbond_5y"] = prices["CAGB_5Y"] / 100.0
            if "CAGB_10Y" in prices:
                out["gbond_10y"] = prices["CAGB_10Y"] / 100.0
            return out
    except Exception:
        _log.debug("BoC rates unavailable from ext_market_daily", exc_info=True)
    return result  # return original (may have "error" key)


def _fmt_pct(val: Any) -> str:
    """Valet returns decimals (0.0275) or percents (2.75); normalise to '2.75%'."""
    if val is None:
        return EM_DASH
    try:
        f = float(val)
    except (TypeError, ValueError):
        return EM_DASH
    if abs(f) < 0.5:          # stored as a decimal fraction
        f *= 100.0
    return f"{f:.2f}%"


_FIELDS = [
    ("policy_rate", "Policy rate"),
    ("corra",       "CORRA (overnight)"),
    ("gbond_2y",    "Canada 2-year"),
    ("gbond_5y",    "Canada 5-year"),
    ("gbond_10y",   "Canada 10-year"),
]


def build_boc_rows(rates: Dict[str, Any]) -> List[Tuple[str, str]]:
    """Turn a rates dict into [(label, formatted_value), ...]."""
    return [(label, _fmt_pct(rates.get(key))) for key, label in _FIELDS]


def has_any_rate(rates: Dict[str, Any]) -> bool:
    """True if at least one rate series came back with a usable value."""
    return any(rates.get(k) is not None for k, _ in _FIELDS)
