"""
dashboard/cross_asset.py
========================
Cross-asset layer: turn traditional market prices (rates, FX, oil) into
implied probabilities for Kalshi strike contracts, and flag contracts whose
Kalshi price disagrees with the model by more than the cost of trading.

Models
------
* FX and oil: driftless lognormal terminal distribution (Black-Scholes digital,
  r = 0). P(S_T > K) = N(d2), d2 = (ln(S/K) - σ²T/2) / (σ√T). σ defaults to the
  30-day realised volatility of daily closes.
* Policy rates: normal distribution for the rate after the meeting, centred on
  a market-implied expectation, σ = 25 bp × √(meetings to expiry).

The edge test is fee-aware, mirroring the arbitrage filter: buying YES needs
model − ask − fee(ask) > 0; selling YES (buying NO) needs bid − model − fee(bid) > 0.
Everything above the data-fetch section is pure and unit tested.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd
from scipy.stats import norm

from engine.fees import kalshi_taker_fee

_log = logging.getLogger(__name__)

SECONDS_PER_YEAR = 365.25 * 86400
FOMC_MEETINGS_PER_YEAR = 8
RATE_STEP_PCT = 0.25


@dataclass(frozen=True)
class Asset:
    key: str
    label: str
    yahoo: str            # Yahoo Finance symbol for the reference price
    series: tuple         # Kalshi series tickers priced off this asset
    model: str            # "lognormal" or "rate"
    unit: str             # display unit for strikes
    decimals: int


ASSETS: Dict[str, Asset] = {
    a.key: a for a in (
        Asset("wti", "WTI crude oil", "CL=F", ("KXWTI", "KXWTIW"), "lognormal", "$", 2),
        Asset("usdcad", "USD/CAD", "USDCAD=X", ("KXUSDCADAW",), "lognormal", "", 4),
        Asset("eurusd", "EUR/USD", "EURUSD=X", ("KXEURUSDAW",), "lognormal", "", 4),
        Asset("usdjpy", "USD/JPY", "JPY=X", ("KXUSDJPY",), "lognormal", "", 3),
        Asset("fed", "Fed funds target (upper bound)", "^IRX", ("KXFED",), "rate", "%", 2),
    )
}


# -- Models (pure) -----------------------------------------------------------------------

def lognormal_above(spot: float, strike: float, vol: float, t_years: float) -> float:
    """Risk-neutral P(S_T > K) with zero drift."""
    if spot <= 0 or strike <= 0:
        return float("nan")
    if t_years <= 0 or vol <= 0:
        return 1.0 if spot > strike else 0.0
    sd = vol * math.sqrt(t_years)
    d2 = (math.log(spot / strike) - 0.5 * sd * sd) / sd
    return float(norm.cdf(d2))


def normal_above(mean: float, strike: float, sigma: float) -> float:
    """P(X > K) for X ~ N(mean, sigma²)."""
    if sigma <= 0:
        return 1.0 if mean > strike else 0.0
    return float(norm.sf((strike - mean) / sigma))


def rate_sigma(t_years: float) -> float:
    """Uncertainty of the policy rate (in % points) at a horizon: 25bp per meeting, √n."""
    meetings = max(1.0, t_years * FOMC_MEETINGS_PER_YEAR)
    return RATE_STEP_PCT * math.sqrt(meetings)


def contract_probability(
    strike_type: str, floor: Optional[float], cap: Optional[float], above_fn,
) -> Optional[float]:
    """Probability that a Kalshi strike contract pays, given P(X > k) as ``above_fn(k)``.

    strike_type follows the Kalshi API: greater / greater_or_equal / less /
    less_or_equal / between. Continuous models make > and >= identical.
    """
    st = (strike_type or "").lower()
    try:
        if st in ("greater", "greater_or_equal") and floor is not None:
            return above_fn(floor)
        if st in ("less", "less_or_equal") and cap is not None:
            return 1.0 - above_fn(cap)
        if st == "between" and floor is not None and cap is not None and cap > floor:
            return above_fn(floor) - above_fn(cap)
    except (ValueError, ZeroDivisionError):
        return None
    return None


def realised_vol(closes: Sequence[float], window: int = 30, periods_per_year: int = 252) -> Optional[float]:
    """Annualised close-to-close volatility of the last ``window`` returns."""
    arr = np.asarray([c for c in closes if c and c > 0], dtype=float)
    if len(arr) < 6:
        return None
    rets = np.diff(np.log(arr))[-window:]
    if len(rets) < 5:
        return None
    return float(np.std(rets, ddof=1) * math.sqrt(periods_per_year))


def years_until(close_time: Any, now: Optional[datetime] = None) -> Optional[float]:
    if close_time is None:
        return None
    now = now or datetime.now(timezone.utc)
    try:
        ts = pd.Timestamp(close_time)
    except (ValueError, TypeError):
        return None
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    secs = (ts.to_pydatetime() - now).total_seconds()
    return secs / SECONDS_PER_YEAR if secs > 0 else None


def score_contracts(
    markets: List[Dict[str, Any]],
    asset: Asset,
    reference: float,
    vol: Optional[float] = None,
    now: Optional[datetime] = None,
) -> pd.DataFrame:
    """Model probability, Kalshi prices and fee-aware edge for each contract.

    ``reference`` is the spot price (lognormal assets) or the expected rate in %
    (rate assets). Contracts without a two-sided quote or a usable strike are skipped.
    """
    rows = []
    for m in markets:
        bid, ask = m.get("yes_bid"), m.get("yes_ask")
        if not bid or not ask or ask <= bid:
            continue
        t = years_until(m.get("close_time"), now)
        if t is None:
            continue
        if asset.model == "rate":
            sigma = rate_sigma(t)
            above = lambda k, s=sigma: normal_above(reference, k, s)  # noqa: E731
        else:
            if not vol:
                continue
            above = lambda k, tt=t: lognormal_above(reference, k, vol, tt)  # noqa: E731
        p = contract_probability(m.get("strike_type"), m.get("floor_strike"), m.get("cap_strike"), above)
        if p is None or math.isnan(p):
            continue
        p = min(max(p, 0.0), 1.0)
        mid = (bid + ask) / 2.0
        buy_edge = p - ask - kalshi_taker_fee(ask)
        sell_edge = bid - p - kalshi_taker_fee(bid)
        if buy_edge > 0:
            signal, edge = "Buy YES", buy_edge
        elif sell_edge > 0:
            signal, edge = "Buy NO", sell_edge
        else:
            signal, edge = "", max(buy_edge, sell_edge)
        rows.append({
            "ticker": m.get("ticker", ""),
            "event": m.get("event_ticker", ""),
            "contract": m.get("subtitle") or m.get("title") or m.get("ticker", ""),
            "strike_type": m.get("strike_type"),
            "strike": m.get("floor_strike") if m.get("floor_strike") is not None else m.get("cap_strike"),
            "cap": m.get("cap_strike"),
            "close_time": m.get("close_time"),
            "days": t * 365.25,
            "bid": bid, "ask": ask, "mid": mid,
            "model": p,
            "gap": mid - p,
            "signal": signal,
            "edge_after_fees": edge,
            "volume": m.get("volume", 0.0),
        })
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    return df.sort_values(["event", "strike"]).reset_index(drop=True)


def model_curve(asset: Asset, reference: float, vol: Optional[float], t_years: float,
                lo: float, hi: float, n: int = 120) -> pd.DataFrame:
    """P(X > k) across a strike grid, for plotting against Kalshi prices."""
    ks = np.linspace(lo, hi, n)
    if asset.model == "rate":
        s = rate_sigma(t_years)
        ps = [normal_above(reference, k, s) for k in ks]
    else:
        ps = [lognormal_above(reference, k, vol or 0.0, t_years) for k in ks]
    return pd.DataFrame({"strike": ks, "p_above": ps})


# -- Reference data (network) --------------------------------------------------------------

def fetch_reference(asset: Asset) -> Dict[str, Any]:
    """Latest close, 30-day realised vol and recent history for an asset via yfinance."""
    import yfinance as yf

    hist = yf.Ticker(asset.yahoo).history(period="3mo", interval="1d", auto_adjust=False)
    if hist is None or hist.empty:
        raise RuntimeError(f"No Yahoo Finance data for {asset.yahoo}")
    closes = hist["Close"].dropna()
    last_ts = closes.index[-1]
    return {
        "price": float(closes.iloc[-1]),
        "as_of": pd.Timestamp(last_ts).tz_convert("UTC") if pd.Timestamp(last_ts).tzinfo else pd.Timestamp(last_ts, tz="UTC"),
        "vol": realised_vol(closes.tolist()),
        "history": closes.reset_index().rename(columns={closes.index.name or "index": "date", "Close": "close"}),
        "source": f"Yahoo Finance {asset.yahoo}",
    }
