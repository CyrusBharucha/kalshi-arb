"""
dashboard/kalshi_public.py
==========================
Thin, cached client for Kalshi's public (unauthenticated) market-data API.

Used where the Synthesis WebSocket is not available or not needed:
* the Order Book page falls back to a REST snapshot of the L2 book;
* the Cross-Asset page pulls rate, FX and oil contracts by series.

Kalshi's order book endpoint returns BID ladders only, one for YES and one for
NO. A YES ask is the complement of a NO bid: buying YES at p is the same trade
as selling NO at 1 - p. ``parse_orderbook`` does that conversion so callers get
YES bids and YES asks, best price first.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

import requests
import streamlit as st

_log = logging.getLogger(__name__)

BASE_URL = "https://api.elections.kalshi.com/trade-api/v2"
_HEADERS = {"Accept": "application/json", "User-Agent": "kalshi-arb-dashboard"}
_TIMEOUT = 8


class KalshiUnavailable(RuntimeError):
    """Raised when the public API cannot be reached or answers with an error."""


def _get(path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    try:
        resp = requests.get(f"{BASE_URL}{path}", params=params, headers=_HEADERS, timeout=_TIMEOUT)
    except requests.RequestException as exc:
        raise KalshiUnavailable(f"Kalshi API unreachable ({type(exc).__name__})") from exc
    if resp.status_code == 404:
        raise KalshiUnavailable("Not found on Kalshi")
    if resp.status_code >= 400:
        raise KalshiUnavailable(f"Kalshi API returned HTTP {resp.status_code}")
    try:
        return resp.json()
    except ValueError as exc:
        raise KalshiUnavailable("Kalshi API returned invalid JSON") from exc


# -- Parsing (pure) ---------------------------------------------------------------------

def _price(v: Any) -> Optional[float]:
    """Accept '0.4500' dollar strings or integer cents; return dollars."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if isinstance(v, int) or (f > 1.0 and f <= 100.0):
        f = f / 100.0
    return f if 0.0 < f < 1.0 else None


def _ladder(levels: Any) -> List[Tuple[float, float]]:
    out: List[Tuple[float, float]] = []
    for lvl in levels or []:
        if not isinstance(lvl, (list, tuple)) or len(lvl) < 2:
            continue
        p = _price(lvl[0])
        try:
            q = float(lvl[1])
        except (TypeError, ValueError):
            continue
        if p is not None and q > 0:
            out.append((p, q))
    return out


def parse_orderbook(payload: Dict[str, Any]) -> Dict[str, List[Tuple[float, float]]]:
    """Return {'bids': [(price, qty)...] best first, 'asks': [...] best first} for YES."""
    book = payload.get("orderbook_fp") or payload.get("orderbook") or {}
    yes_raw = book.get("yes_dollars") if book.get("yes_dollars") is not None else book.get("yes")
    no_raw = book.get("no_dollars") if book.get("no_dollars") is not None else book.get("no")
    yes_bids = sorted(_ladder(yes_raw), key=lambda x: -x[0])
    no_bids = _ladder(no_raw)
    yes_asks = sorted(((round(1.0 - p, 4), q) for p, q in no_bids), key=lambda x: x[0])
    return {"bids": yes_bids, "asks": yes_asks}


def market_quote(m: Dict[str, Any]) -> Dict[str, Any]:
    """Normalise a Kalshi market object to the fields the dashboard uses."""
    def first(*keys):
        for k in keys:
            if m.get(k) not in (None, ""):
                return m.get(k)
        return None

    def num(*keys) -> Optional[float]:
        v = first(*keys)
        try:
            return float(v) if v is not None else None
        except (TypeError, ValueError):
            return None

    return {
        "ticker": m.get("ticker", ""),
        "event_ticker": m.get("event_ticker", ""),
        "title": m.get("title") or "",
        "subtitle": first("yes_sub_title", "subtitle") or "",
        "strike_type": m.get("strike_type") or "",
        "floor_strike": num("floor_strike"),
        "cap_strike": num("cap_strike"),
        "close_time": m.get("close_time") or m.get("expiration_time"),
        "yes_bid": _price(first("yes_bid_dollars", "yes_bid")),
        "yes_ask": _price(first("yes_ask_dollars", "yes_ask")),
        "last": _price(first("last_price_dollars", "last_price")),
        "volume": num("volume_fp", "volume") or 0.0,
        "open_interest": num("open_interest_fp", "open_interest") or 0.0,
        "status": m.get("status") or "",
    }


# -- Cached fetchers ------------------------------------------------------------------------

@st.cache_data(ttl=10, show_spinner=False, max_entries=64)
def orderbook(ticker: str) -> Dict[str, List[Tuple[float, float]]]:
    return parse_orderbook(_get(f"/markets/{ticker}/orderbook"))


@st.cache_data(ttl=300, show_spinner=False, max_entries=256)
def market(ticker: str) -> Dict[str, Any]:
    return market_quote(_get(f"/markets/{ticker}").get("market") or {})


@st.cache_data(ttl=120, show_spinner=False, max_entries=32)
def series_markets(series_ticker: str, max_pages: int = 3) -> List[Dict[str, Any]]:
    """Open markets for one series (e.g. KXWTI), normalised."""
    out: List[Dict[str, Any]] = []
    cursor = None
    for _ in range(max_pages):
        params = {"series_ticker": series_ticker, "status": "open", "limit": 1000}
        if cursor:
            params["cursor"] = cursor
        data = _get("/markets", params)
        out.extend(market_quote(m) for m in data.get("markets") or [])
        cursor = data.get("cursor")
        if not cursor:
            break
    return out
