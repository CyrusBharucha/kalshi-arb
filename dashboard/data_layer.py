"""
dashboard/data_layer.py
=======================
Analytics-database helpers shared by the dashboard and the WebSocket bridge.

The dashboard's detection data comes from ``dashboard.detections`` (live arb
store) and ``dashboard.research_log`` (committed research logs). This module
only keeps what still talks to the analytics Postgres database:

* ``warm_up``             - open both connection pools in the background so
                            the first System page render is not a cold start.
* ``get_system_health``   - one round-trip health/size probe for the System page.
* ``upsert_ext_prices``   - writer used by ws_bridge's yield/VIX thread.

Nothing here runs at import time.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import date
from pathlib import Path
from typing import Any, Dict

import streamlit as st

logger = logging.getLogger(__name__)

_SQLITE_PATH = Path(__file__).resolve().parent / "dashboard.db"

_warmup_lock = threading.Lock()
_warmup_started = False


def database_configured() -> bool:
    """True when a Postgres URL is available (env or Streamlit secrets)."""
    if os.environ.get("DATABASE_URL"):
        return True
    try:
        return bool(st.secrets.get("DATABASE_URL"))
    except Exception:  # no secrets.toml
        return False


def warm_up() -> bool:
    """Open the analytics and live-arb connection pools in a daemon thread.

    Returns True if a warm-up thread was started. It is skipped when no
    database URL is configured (it would only hit localhost and fail) and
    runs at most once per process.
    """
    global _warmup_started
    if not database_configured():
        return False
    with _warmup_lock:
        if _warmup_started:
            return False
        _warmup_started = True

    def _run() -> None:
        try:
            import dashboard.live_arb_store as store
            if not getattr(store, "_pg_ok", False):
                store._get_pg_engine()
        except Exception as exc:
            logger.info("Live-arb store warm-up failed: %s", exc)
        try:
            get_system_health()
        except Exception as exc:
            logger.info("Analytics DB warm-up failed: %s", exc)

    threading.Thread(target=_run, daemon=True, name="neon-warmup").start()
    return True


# Backwards-compatible name used by older entry points.
_warmup_neon_bg = warm_up


_HEALTH_SQL = """
    WITH
      m_cnt   AS (SELECT COUNT(*) AS n FROM markets),
      e_cnt   AS (SELECT COUNT(*) AS n FROM events),
      t_cnt   AS (SELECT COUNT(*) AS n FROM trades),
      r_cnt   AS (SELECT COUNT(*) AS n FROM contract_relationships),
      a_cnt   AS (SELECT COUNT(*) AS n FROM arbitrage_opportunities WHERE status='open'),
      snap_ts AS (SELECT MAX(snapshot_ts) AS ts FROM market_snapshots),
      l2_cnt  AS (SELECT COUNT(*) AS n FROM l2_snapshots),
      db_sz   AS (SELECT pg_size_pretty(pg_database_size(current_database())) AS sz)
    SELECT m_cnt.n, e_cnt.n, t_cnt.n, r_cnt.n, a_cnt.n,
           snap_ts.ts, l2_cnt.n, db_sz.sz
    FROM m_cnt, e_cnt, t_cnt, r_cnt, a_cnt, snap_ts, l2_cnt, db_sz
"""

_HEALTH_KEYS = (
    "markets_total", "events_total", "trades_total", "relationships_total",
    "arb_opportunities_open", "latest_snapshot_ts", "l2_snapshots_total",
    "db_size_mb",
)


def _empty_health() -> Dict[str, Any]:
    health: Dict[str, Any] = {k: None for k in _HEALTH_KEYS}
    health.update(db_connected=False, db_latency_ms=None, db_mode=None)
    return health


def _sqlite_health(health: Dict[str, Any]) -> Dict[str, Any]:
    """Fill counts from the bundled SQLite snapshot when Postgres is down."""
    import sqlite3
    from contextlib import closing

    if not _SQLITE_PATH.exists():
        return health
    health["db_mode"] = "sqlite"
    queries = {
        "markets_total": "SELECT COUNT(*) FROM markets",
        "relationships_total": "SELECT COUNT(*) FROM contract_relationships",
        "arb_opportunities_open": "SELECT COUNT(*) FROM arbitrage_opportunities",
    }
    try:
        with closing(sqlite3.connect(_SQLITE_PATH)) as conn:
            for key, sql in queries.items():
                try:
                    health[key] = conn.execute(sql).fetchone()[0]
                except sqlite3.Error as exc:
                    logger.debug("SQLite health %s: %s", key, exc)
    except sqlite3.Error as exc:
        logger.info("SQLite health probe failed: %s", exc)
    return health


@st.cache_data(ttl=30, max_entries=1, show_spinner=False)
def get_system_health() -> Dict[str, Any]:
    """Current analytics-DB health. Safe to call when the database is down.

    Keys: db_connected, db_latency_ms, db_size_mb, db_mode, db_error (on
    failure) and row counts for the main tables.
    """
    health = _empty_health()
    if not database_configured():
        health["db_error"] = "DATABASE_URL not configured"
        return _sqlite_health(health)
    try:
        from sqlalchemy import text
        from engine.database.repository import get_engine

        engine = get_engine()
        t0 = time.monotonic()
        with engine.connect() as conn:
            conn.execute(text("SET statement_timeout = '8000'"))
            row = conn.execute(text(_HEALTH_SQL)).fetchone()
        health["db_latency_ms"] = round((time.monotonic() - t0) * 1000, 1)
        health["db_connected"] = True
        health["db_mode"] = "postgres"
        if row:
            health.update(zip(_HEALTH_KEYS, row))
        return health
    except Exception as exc:
        logger.info("Analytics DB health check failed: %s", exc)
        health["db_error"] = str(exc)
    return _sqlite_health(health)


@st.cache_data(ttl=120, max_entries=1)
def get_arb_store_recent(limit: int = 10) -> Dict[str, Any]:
    """Cached: total arb count + most recent rows from `arbs` table. Used by p02 arb store panel."""
    try:
        from engine.database.repository import get_engine
        from sqlalchemy import text
        engine = get_engine()
        with engine.connect() as conn:
            rows = conn.execute(text("""
                SELECT ticker, strategy, net_edge_cents, gross_edge_cents, ts,
                       COUNT(*) OVER() AS total_count
                FROM arbs
                WHERE strategy NOT IN ('yes_no_complement')
                ORDER BY ts DESC
                LIMIT :lim
            """), {"lim": limit}).fetchall()
        if rows:
            return {
                "total_count": int(rows[0][5] or 0),
                "rows": [tuple(r[:5]) for r in rows],  # (ticker, strategy, net, gross, ts)
            }
        return {"total_count": 0, "rows": []}
    except Exception:
        pass
    # Neon fallback: use live_arbs_cloud for recent arb rows
    try:
        import dashboard.live_arb_store as _las_dl_13
        from sqlalchemy import text as _asr_text
        _eng_asr = getattr(_las_dl_13, "_pg_engine", None) or _las_dl_13.get_pg_engine_cached()
        if _eng_asr is not None:
            with _eng_asr.connect() as _c_asr:
                _rows_asr = _c_asr.execute(_asr_text("""
                    SELECT ticker, strategy_type, net_edge_cents, gross_edge_cents, detected_at,
                           COUNT(*) OVER() AS total_count
                    FROM live_arbs_cloud
                    WHERE strategy_type NOT IN ('yes_no_complement')
                    ORDER BY detected_at DESC
                    LIMIT :lim
                """), {"lim": limit}).fetchall()
            if _rows_asr:
                return {
                    "total_count": int(_rows_asr[0][5] or 0),
                    "rows": [tuple(r[:5]) for r in _rows_asr],
                }
    except Exception:
        pass
    return {"total_count": -1, "rows": []}


@st.cache_data(ttl=300, max_entries=20)
def get_ticker_arb_history(ticker_prefix: str) -> Dict[str, Any]:
    """Cached: arb count + avg edge for a ticker prefix (last 30 days). Used by p03 market detail."""
    try:
        from engine.database.repository import get_engine
        from sqlalchemy import text
        engine = get_engine()
        with engine.connect() as conn:
            conn.execute(text("SET statement_timeout = '3000'"))
            row = conn.execute(text("""
                SELECT COUNT(*) AS arb_count, AVG(net_edge_cents) AS avg_edge
                FROM arbs
                WHERE ticker LIKE :prefix
                  AND ts >= NOW() - INTERVAL '30 days'
                  AND strategy NOT IN ('yes_no_complement')
            """), {"prefix": f"{ticker_prefix}%"}).fetchone()
        if row:
            return {"count": int(row[0] or 0), "avg_edge": float(row[1]) if row[1] is not None else None}
        return {"count": 0, "avg_edge": None}
    except Exception:
        # SQLite fallback
        try:
            c = _sqlite_conn()
            if c:
                r = c.execute(
                    "SELECT COUNT(*) AS arb_count, AVG(net_edge_cents) AS avg_edge "
                    "FROM arbs WHERE ticker LIKE ? AND created_at >= datetime('now', '-30 days') AND strategy NOT IN ('yes_no_complement')",
                    (f"{ticker_prefix}%",),
                ).fetchone()
                c.close()
                if r:
                    return {"count": int(r[0] or 0), "avg_edge": float(r[1]) if r[1] is not None else None}
        except Exception:
            pass
        # Neon fallback: query live_arbs_cloud by ticker prefix
        try:
            import dashboard.live_arb_store as _las_dl_14
            from sqlalchemy import text as _tah_text
            _tah_engine = getattr(_las_dl_14, "_pg_engine", None) or _las_dl_14.get_pg_engine_cached()
            if _tah_engine is not None:
                with _tah_engine.connect() as _tah_conn:
                    _tah_row = _tah_conn.execute(_tah_text(
                        "SELECT COUNT(*), AVG(net_edge_cents) FROM live_arbs_cloud "
                        "WHERE ticker LIKE :prefix AND detected_at >= NOW()-INTERVAL '30 days' "
                        "AND strategy_type NOT IN ('yes_no_complement')"
                    ), {"prefix": f"{ticker_prefix}%"}).fetchone()
                if _tah_row:
                    return {"count": int(_tah_row[0] or 0), "avg_edge": float(_tah_row[1]) if _tah_row[1] is not None else None}
        except Exception:
            pass
        return {"count": 0, "avg_edge": None}


def upsert_ext_prices(prices: dict) -> None:
    """Upsert today's external closes into ext_market_daily.

    ``prices`` maps an asset key (e.g. "us2y", "vix") to a float close.
    """
    rows = [
        {"asset": key, "src": "yahoo_finance", "date": date.today().isoformat(),
         "close": float(val)}
        for key, val in (prices or {}).items()
        if val is not None
    ]
    if not rows or not database_configured():
        return
    try:
        from sqlalchemy import text
        from engine.database.repository import get_engine

        with get_engine().begin() as conn:
            conn.execute(text("""
                INSERT INTO ext_market_daily
                    (asset_name, source, obs_date, close_val)
                SELECT :asset, :src, CAST(:date AS DATE), :close
                ON CONFLICT (asset_name, obs_date) DO UPDATE SET
                    close_val  = EXCLUDED.close_val,
                    fetched_at = NOW()
            """), rows)
    except Exception as exc:
        logger.warning("upsert_ext_prices failed: %s", exc)
