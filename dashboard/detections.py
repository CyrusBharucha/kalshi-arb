"""
dashboard/detections.py
=======================
Read access to detected arbitrage candidates for the dashboard pages.

Every detection the scanners emit is persisted by ``live_arb_store`` to Neon
(``live_arbs_cloud``) and/or local SQLite (``live_arbs``). This module loads
them with ONE query per cache window and normalises both stores (plus the
in-memory session queue) to a single DataFrame schema:

    detected_at  datetime64[UTC]
    strategy     str   (live_arb_store strategy key)
    ticker       str   (market ticker, or "A / B" for pair trades)
    event        str   (event ticker)
    n_legs       int
    gross_c      float (edge before fees, cents per set)
    fees_c       float (Kalshi taker fees for all legs, cents)
    net_c        float (gross - fees)
    contracts    float (executable size from L2 depth; NaN when unknown)
    confidence   str   (HIGH / MED / LOW from depth)
    source       str   ("neon", "sqlite" or "session")

All aggregation helpers below are pure functions of that frame.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

import pandas as pd
import streamlit as st

from dashboard.fmt import event_of

_log = logging.getLogger(__name__)

COLUMNS = [
    "detected_at", "strategy", "ticker", "event", "n_legs", "gross_c", "fees_c",
    "net_c", "contracts", "confidence", "source",
]
MAX_ROWS = 20_000

_SELECT = (
    "SELECT detected_at, strategy_type, ticker, {legs} AS legs, gross_edge_cents, fees_cents, "
    "net_edge_cents, executable_contracts, confidence FROM {table} "
    "WHERE detected_at >= {cutoff} AND strategy_type <> 'yes_no_complement' "
    "AND gross_edge_cents > 0 AND ticker <> '' "
    "ORDER BY detected_at DESC LIMIT {limit}"
)


def empty_frame() -> pd.DataFrame:
    df = pd.DataFrame({c: pd.Series(dtype="object") for c in COLUMNS})
    df["detected_at"] = pd.to_datetime(df["detected_at"], utc=True)
    for c in ("n_legs", "gross_c", "fees_c", "net_c", "contracts"):
        df[c] = pd.to_numeric(df[c])
    return df


def _count_legs(legs: Any, ticker: str) -> int:
    if isinstance(legs, str) and legs.strip():
        try:
            legs = json.loads(legs)
        except ValueError:
            legs = None
    if isinstance(legs, (list, tuple)) and legs:
        return len(legs)
    if " / " in ticker:
        return ticker.count(" / ") + 1
    return 1


def normalise(raw: pd.DataFrame, source: str) -> pd.DataFrame:
    """Map a raw store frame (live_arbs column names) to the dashboard schema."""
    if raw is None or raw.empty:
        return empty_frame()
    df = pd.DataFrame()
    df["detected_at"] = pd.to_datetime(raw["detected_at"], utc=True, errors="coerce", format="mixed")
    df["strategy"] = raw["strategy_type"].astype(str)
    df["ticker"] = raw["ticker"].astype(str)
    df["event"] = df["ticker"].map(event_of)
    legs = raw["legs"] if "legs" in raw else pd.Series([None] * len(raw), index=raw.index)
    df["n_legs"] = [_count_legs(l, t) for l, t in zip(legs, df["ticker"])]
    df["gross_c"] = pd.to_numeric(raw["gross_edge_cents"], errors="coerce")
    df["fees_c"] = pd.to_numeric(raw["fees_cents"], errors="coerce")
    df["net_c"] = pd.to_numeric(raw["net_edge_cents"], errors="coerce")
    contracts = raw["executable_contracts"] if "executable_contracts" in raw else None
    df["contracts"] = pd.to_numeric(contracts, errors="coerce") if contracts is not None else float("nan")
    conf = raw["confidence"] if "confidence" in raw else None
    df["confidence"] = conf.fillna("").astype(str) if conf is not None else ""
    df["source"] = source
    if "raw_index" in raw:
        df["raw_index"] = raw["raw_index"].to_numpy()
    df = df.dropna(subset=["detected_at"])
    return drop_sports(df).reset_index(drop=True)


def drop_sports(df: pd.DataFrame) -> pd.DataFrame:
    """Sports books are thin and stale; the scanners already skip them, old rows may not."""
    try:
        from dashboard.live_arb_store import _SPORTS_PREFIXES
    except ImportError:
        return df
    if df.empty:
        return df
    mask = df["ticker"].str.upper().str.startswith(tuple(_SPORTS_PREFIXES))
    return df[~mask]


def from_session(opps: Iterable[Dict[str, Any]]) -> pd.DataFrame:
    """Convert in-memory scanner opportunities (LiveState queue / REST tracker) to the schema."""
    rows: List[Dict[str, Any]] = []
    for i, o in enumerate(opps or []):
        ticker = str(o.get("ticker") or o.get("event_ticker") or "")
        if not ticker:
            continue
        ts = o.get("detected_at_ts") or o.get("opened_at") or time.time()
        legs = o.get("legs") or o.get("tickers")
        rows.append({
            "detected_at": pd.to_datetime(float(ts), unit="s", utc=True),
            "strategy_type": o.get("strategy", ""),
            "ticker": ticker,
            "legs": legs,
            "gross_edge_cents": o.get("gross_edge_cents"),
            "fees_cents": o.get("fees_cents", o.get("total_fees_cents")),
            "net_edge_cents": o.get("net_edge_cents"),
            "executable_contracts": o.get("executable_contracts", o.get("max_contracts")),
            "confidence": o.get("confidence"),
            "raw_index": i,
        })
    if not rows:
        return empty_frame()
    return normalise(pd.DataFrame(rows), "session")


# -- Loading ------------------------------------------------------------------------

def _load_neon(engine, days_back: int) -> pd.DataFrame:
    from sqlalchemy import text
    sql = _SELECT.format(
        table="live_arbs_cloud", legs="legs::text",
        cutoff="NOW() - make_interval(days => :days)", limit=MAX_ROWS,
    )
    with engine.connect() as conn:
        raw = pd.read_sql(text(sql), conn, params={"days": int(days_back)})
    return normalise(raw, "neon")


def _load_sqlite(days_back: int) -> pd.DataFrame:
    from dashboard import live_arb_store as store
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - days_back * 86400))
    sql = _SELECT.format(table="live_arbs", legs="legs", cutoff="?", limit=MAX_ROWS)
    conn = store._get_sqlite()
    with store._sqlite_lock:
        raw = pd.read_sql(sql, conn, params=(cutoff,))
    return normalise(raw, "sqlite")


@st.cache_data(ttl=60, show_spinner=False, max_entries=8)
def load(days_back: int = 3650) -> Tuple[pd.DataFrame, Optional[str]]:
    """All stored detections in the window, newest first. Returns (frame, error)."""
    try:
        from dashboard.live_arb_store import get_pg_engine_cached
        engine = get_pg_engine_cached()
    except Exception as exc:
        _log.debug("pg engine unavailable: %s", exc)
        engine = None
    if engine is not None:
        try:
            return _load_neon(engine, days_back), None
        except Exception as exc:
            _log.warning("Neon detection query failed, using SQLite: %s", exc)
    try:
        return _load_sqlite(days_back), None
    except Exception as exc:
        _log.warning("SQLite detection query failed: %s", exc)
        return empty_frame(), str(exc)


def session_opportunities() -> List[Dict[str, Any]]:
    """Raw opportunity dicts from this server process: WebSocket queue, then REST tracker."""
    opps: List[Dict[str, Any]] = []
    try:
        from dashboard.live_state import get_live_state
        opps.extend(dict(o, source="websocket") for o in get_live_state().get_recent_opportunities(limit=200))
    except Exception:
        _log.debug("live state unavailable", exc_info=True)
    try:
        from dashboard.rest_scanner import get_arb_history, get_open_arbs
        for o in get_open_arbs():
            opps.append(dict(o, ticker=o.get("event_ticker"), source="rest", open=True))
        for o in get_arb_history():
            opps.append(dict(o, ticker=o.get("event_ticker"), source="rest", open=False))
    except Exception:
        _log.debug("rest scanner unavailable", exc_info=True)
    return opps


def session_frame(opps: Optional[List[Dict[str, Any]]] = None) -> pd.DataFrame:
    """Detections from this server process, newest first. ``raw_index`` points into ``opps``."""
    opps = session_opportunities() if opps is None else opps
    df = from_session(opps)
    return df.sort_values("detected_at", ascending=False) if not df.empty else df


# -- Aggregation (pure) -----------------------------------------------------------------

def summary(df: pd.DataFrame) -> Dict[str, Any]:
    """Headline numbers for a detection frame."""
    if df is None or df.empty:
        return {
            "n": 0, "events": 0, "executable": 0, "fee_killed": 0, "survival": None,
            "best_net": None, "best_gross": None, "median_gross": None,
            "median_fees": None, "first": None, "last": None,
        }
    executable = int((df["net_c"] > 0).sum())
    return {
        "n": int(len(df)),
        "events": int(df["event"].nunique()),
        "executable": executable,
        "fee_killed": int(((df["gross_c"] > 0) & (df["net_c"] <= 0)).sum()),
        "survival": executable / len(df),
        "best_net": float(df["net_c"].max()),
        "best_gross": float(df["gross_c"].max()),
        "median_gross": float(df["gross_c"].median()),
        "median_fees": float(df["fees_c"].median()),
        "first": df["detected_at"].min(),
        "last": df["detected_at"].max(),
    }


def daily_counts(df: pd.DataFrame) -> pd.DataFrame:
    """Detections per UTC day and strategy: columns day, strategy, n."""
    if df is None or df.empty:
        return pd.DataFrame(columns=["day", "strategy", "n"])
    out = (df.assign(day=df["detected_at"].dt.floor("D"))
             .groupby(["day", "strategy"], as_index=False).size()
             .rename(columns={"size": "n"}))
    return out.sort_values("day")


def by_event(df: pd.DataFrame) -> pd.DataFrame:
    """One row per event: sightings, best gross/net, fees, first/last seen."""
    if df is None or df.empty:
        return pd.DataFrame(columns=["event", "strategy", "sightings", "best_gross", "best_net",
                                     "fees", "n_legs", "first_seen", "last_seen"])
    g = df.groupby("event")
    out = pd.DataFrame({
        "strategy": g["strategy"].agg(lambda s: s.mode().iat[0]),
        "sightings": g.size(),
        "best_gross": g["gross_c"].max(),
        "best_net": g["net_c"].max(),
        "fees": g["fees_c"].median(),
        "n_legs": g["n_legs"].max(),
        "first_seen": g["detected_at"].min(),
        "last_seen": g["detected_at"].max(),
    }).reset_index()
    return out.sort_values(["best_net", "sightings"], ascending=[False, False]).reset_index(drop=True)


def hour_of_day(df: pd.DataFrame) -> pd.DataFrame:
    """Detections by UTC hour (0-23), zero-filled."""
    hours = pd.DataFrame({"hour": range(24)})
    if df is None or df.empty:
        return hours.assign(n=0)
    counts = df["detected_at"].dt.hour.value_counts().rename_axis("hour").reset_index(name="n")
    return hours.merge(counts, on="hour", how="left").fillna({"n": 0}).astype({"n": int})
