"""
dashboard/market_discovery.py
==============================
Discovers Kalshi markets for live arb scanning.

Two modes:
  1. Synthesis REST API  — preferred; returns all markets with open_interest > 0
     (~42k tickers) together with event groupings needed by the ME/threshold
     scanners. Caches to disk; refreshes every SYNTHESIS_CACHE_TTL_H hours.
  2. Kalshi public REST API — fallback when no SYNTHESIS_SECRET_KEY is set.

Root-cause context: Synthesis WebSocket only streams data for tickers named
explicitly in the subscribe message (venue-only subscribe is a silent no-op,
verified via a live raw-frame trace on 2026-08-24).
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Synthesis-based discovery (primary)
# ---------------------------------------------------------------------------
_SYNTHESIS_BASE        = "https://synthesis.trade"
_SYNTHESIS_CACHE_PATH  = Path(__file__).parent.parent / "data" / "synthesis_markets_cache.json"
SYNTHESIS_CACHE_TTL_H  = 6        # hours between refreshes
_SYNTHESIS_MIN_OI      = 0.0      # open_interest threshold; 0 = all markets
# A stale cache is only preferred over a smaller fresh fetch when the stale
# cache itself is recent. An old cache is bigger because it still lists
# markets that have since settled, so "bigger" does not mean "better".
SYNTHESIS_STALE_FALLBACK_MAX_H = 24
_CACHE_SCHEMA_VERSION  = 2

# Last discovery outcome, readable by the dashboard System page / diagnostics.
# Keys: source ("cache" | "api" | "stale_cache" | "none"), fetched_at (epoch or
# None), ticker_count, error (str or None), auth_failed (bool), updated_at.
last_discovery_status: Dict[str, Any] = {
    "source": "none",
    "fetched_at": None,
    "ticker_count": 0,
    "error": None,
    "auth_failed": False,
    "updated_at": None,
}


class SynthesisAuthError(RuntimeError):
    """Synthesis rejected the API key (HTTP 401/403)."""


def _set_status(**kwargs: Any) -> None:
    last_discovery_status.update(kwargs)
    last_discovery_status["updated_at"] = time.time()


# ---------------------------------------------------------------------------
# Expired-market filter
# ---------------------------------------------------------------------------
_DATE_RE = re.compile(
    r"(\d{2})(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)(\d{2})",
    re.IGNORECASE,
)
_MONTHS = {"JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
           "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12}


def ticker_date_is_past(ticker: str, today: Optional[datetime] = None) -> bool:
    """True if the ticker encodes a YYMONDD date that is before today (UTC).

    Tickers with no embedded day (e.g. ``KXNBA-27-LAL``) are never treated as
    past, so this only drops markets we can prove have already closed.
    """
    m = _DATE_RE.search(ticker)
    if not m:
        return False
    try:
        d = datetime(2000 + int(m.group(1)), _MONTHS[m.group(2).upper()],
                     int(m.group(3)), tzinfo=timezone.utc).date()
    except (ValueError, KeyError):
        return False
    today_d = (today or datetime.now(timezone.utc)).date()
    return d < today_d


def prune_expired(
    tickers: List[str], event_groups: Dict[str, List[str]],
) -> Tuple[List[str], Dict[str, List[str]]]:
    """Drop tickers whose embedded date has passed; drop emptied groups."""
    live = [t for t in tickers if not ticker_date_is_past(t)]
    groups: Dict[str, List[str]] = {}
    for eid, tks in event_groups.items():
        kept = [t for t in tks if not ticker_date_is_past(t)]
        if kept:
            groups[eid] = kept
    return live, groups


# ---------------------------------------------------------------------------
# Cache file helpers
# ---------------------------------------------------------------------------
def read_cache(path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Load the market cache. Returns None if missing or unreadable.

    The returned dict always has ``tickers``, ``event_groups`` and
    ``fetched_at`` (epoch seconds, or None for a legacy cache written before
    fetch times were recorded; such a cache is always treated as expired).
    """
    path = path or _SYNTHESIS_CACHE_PATH
    if not path.exists():
        return None
    try:
        with open(path) as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        logger.warning("Synthesis cache unreadable (%s): %s", path, exc)
        return None
    fetched_at = data.get("fetched_at")
    try:
        fetched_at = float(fetched_at) if fetched_at is not None else None
    except (TypeError, ValueError):
        fetched_at = None
    return {
        "tickers": list(data.get("tickers") or []),
        "event_groups": dict(data.get("event_groups") or {}),
        "fetched_at": fetched_at,
    }


def cache_age_hours(fetched_at: Optional[float], now: Optional[float] = None) -> float:
    """Hours since the cache was fetched; +inf when the fetch time is unknown.

    Deliberately NOT based on file mtime: a git checkout (e.g. every Streamlit
    Cloud reboot) resets mtime to "now", which made months-old data look fresh.
    """
    if fetched_at is None:
        return float("inf")
    return max(0.0, ((now or time.time()) - fetched_at) / 3600)


def write_cache(
    tickers: List[str], event_groups: Dict[str, List[str]],
    path: Optional[Path] = None, fetched_at: Optional[float] = None,
) -> None:
    path = path or _SYNTHESIS_CACHE_PATH
    fetched_at = time.time() if fetched_at is None else fetched_at
    payload = {
        "schema_version": _CACHE_SCHEMA_VERSION,
        "fetched_at": fetched_at,
        "fetched_at_iso": datetime.fromtimestamp(fetched_at, timezone.utc).isoformat(),
        "tickers": tickers,
        "event_groups": event_groups,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w") as fh:
        json.dump(payload, fh)
    os.replace(tmp, path)   # atomic: readers never see a half-written file


def get_cache_info(path: Optional[Path] = None) -> Dict[str, Any]:
    """Small summary of the on-disk cache for diagnostics pages."""
    c = read_cache(path)
    if c is None:
        return {"exists": False, "age_h": None, "size": 0, "fetched_at": None}
    age = cache_age_hours(c["fetched_at"])
    return {
        "exists": True,
        "age_h": None if age == float("inf") else round(age, 1),
        "size": len(c["tickers"]),
        "fetched_at": c["fetched_at"],
    }


def fetch_synthesis_markets(
    min_oi: float = _SYNTHESIS_MIN_OI,
    cache_ttl_hours: float = SYNTHESIS_CACHE_TTL_H,
    force_refresh: bool = False,
) -> Tuple[List[str], Dict[str, List[str]]]:
    """
    Return (tickers, event_groups) from Synthesis REST API.

    tickers      — flat list of all Kalshi market tickers for WS subscription
    event_groups — {event_id: [ticker, ...]} for CE / ME / TH scanning

    Caches result to data/synthesis_markets_cache.json together with the time
    it was fetched; the cache is reused only while that fetch time is within
    ``cache_ttl_hours``.
    Only the cached fallback list is pruned of tickers whose embedded date has
    passed (the live API already returns open markets only).
    A rejected API key is logged at ERROR and recorded in
    ``last_discovery_status`` instead of being retried.
    """
    import requests as _req

    synthesis_key = os.environ.get("SYNTHESIS_SECRET_KEY", "").strip()
    if not synthesis_key:
        logger.warning("SYNTHESIS_SECRET_KEY not set — Synthesis discovery unavailable")
        _set_status(source="none", error="SYNTHESIS_SECRET_KEY not set", auth_failed=False)
        return [], {}

    # --- Load cache (used directly if fresh, else kept as a fallback) -------
    cached = read_cache()
    stale_tickers: List[str] = []
    stale_groups: Dict[str, List[str]] = {}
    stale_age_h = float("inf")
    if cached is not None:
        stale_tickers, stale_groups = prune_expired(cached["tickers"], cached["event_groups"])
        stale_age_h = cache_age_hours(cached["fetched_at"])
        logger.info(
            "Synthesis cache on disk: %d live tickers (%d expired dropped), %d groups, age %s",
            len(stale_tickers), len(cached["tickers"]) - len(stale_tickers), len(stale_groups),
            "unknown (legacy cache, treated as expired)" if stale_age_h == float("inf")
            else f"{stale_age_h:.1f}h",
        )
        if not force_refresh and stale_age_h < cache_ttl_hours and stale_tickers:
            logger.info("Synthesis cache is fresh — skipping API fetch")
            _set_status(source="cache", fetched_at=cached["fetched_at"],
                        ticker_count=len(stale_tickers), error=None, auth_failed=False)
            return stale_tickers, stale_groups

    # --- Fetch from Synthesis REST ------------------------------------------
    headers = {"X-PROJECT-API-KEY": synthesis_key, "User-Agent": "kalshi-arb"}
    tickers: List[str]                    = []
    event_groups: Dict[str, List[str]]   = {}
    offset = 0
    total_events = 0
    fetch_error: Optional[str] = None
    auth_failed = False

    logger.info("Fetching Synthesis Kalshi market list (this takes ~60-90s for full universe)…")
    while True:
        batch = None
        for _attempt in range(3):  # retry up to 3x on timeout/error
            try:
                r = _req.get(
                    f"{_SYNTHESIS_BASE}/api/v1/kalshi/markets?limit=250&offset={offset}",
                    headers=headers,
                    timeout=60,  # Synthesis can be slow
                )
                if r.status_code in (401, 403):
                    raise SynthesisAuthError(
                        f"Synthesis rejected SYNTHESIS_SECRET_KEY (HTTP {r.status_code}). "
                        "The key has probably expired or been revoked — generate a new "
                        "one and update the secret in Streamlit Cloud and GitHub Actions."
                    )
                r.raise_for_status()
                batch = r.json().get("response", [])
                break
            except SynthesisAuthError as exc:
                logger.error("%s", exc)
                fetch_error, auth_failed = str(exc), True
                break   # retrying a rejected key cannot help
            except Exception as exc:
                fetch_error = f"offset={offset}: {exc}"
                logger.warning(
                    "Synthesis fetch error at offset=%d (attempt %d/3): %s",
                    offset, _attempt + 1, exc,
                )
                if _attempt < 2:
                    time.sleep(2 ** _attempt)  # 1s, 2s backoff
        if auth_failed:
            break
        if batch is None:
            logger.error("Synthesis fetch failed after 3 attempts at offset=%d — stopping early", offset)
            break

        if not batch:
            fetch_error = None   # reached the end cleanly
            break

        for event_data in batch:
            ev        = event_data.get("event", {})
            event_id  = ev.get("event_id") or ev.get("series_id", "")
            for m in event_data.get("markets", []):
                ticker = m.get("market_id")
                if not ticker:
                    continue
                oi = float(m.get("open_interest") or 0)
                if oi < min_oi:
                    continue
                tickers.append(ticker)
                if event_id:
                    event_groups.setdefault(event_id, []).append(ticker)

        total_events += len(batch)
        offset += 250
        if offset % 2500 == 0:
            logger.info("  … fetched %d events, %d tickers so far", total_events, len(tickers))

    logger.info(
        "Synthesis fetch %s: %d tickers across %d event groups",
        "complete" if fetch_error is None else "INCOMPLETE",
        len(tickers), len(event_groups),
    )

    # --- Stale-cache fallback ---------------------------------------------
    # Use the old cache only if the fetch got nothing, or if the fetch was cut
    # short AND the cache is recent enough to trust over a partial list.
    use_stale = bool(stale_tickers) and (
        not tickers
        or (fetch_error is not None
            and len(tickers) < len(stale_tickers) // 2
            and stale_age_h < SYNTHESIS_STALE_FALLBACK_MAX_H)
    )
    if use_stale:
        logger.warning(
            "Synthesis fetch returned %d tickers (%s) — using cached list of %d tickers "
            "(age %s) as fallback",
            len(tickers), fetch_error or "no data", len(stale_tickers),
            "unknown" if stale_age_h == float("inf") else f"{stale_age_h:.1f}h",
        )
        _set_status(source="stale_cache",
                    fetched_at=cached["fetched_at"] if cached else None,
                    ticker_count=len(stale_tickers), error=fetch_error,
                    auth_failed=auth_failed)
        return stale_tickers, stale_groups

    # --- Persist cache (only complete fetches) ------------------------------
    if tickers and fetch_error is None:
        try:
            write_cache(tickers, event_groups)
            logger.info("Synthesis market cache saved to %s", _SYNTHESIS_CACHE_PATH)
        except Exception as exc:
            logger.warning("Synthesis cache save failed: %s", exc)

    _set_status(source="api" if tickers else "none",
                fetched_at=time.time() if tickers else None,
                ticker_count=len(tickers), error=fetch_error, auth_failed=auth_failed)
    return tickers, event_groups


# ---------------------------------------------------------------------------
# Kalshi REST fallback (used when Synthesis key absent / as subscription base)
# ---------------------------------------------------------------------------
# trading-api.kalshi.com is the retired host; the public API lives here now.
KALSHI_MARKETS_URL = "https://api.elections.kalshi.com/trade-api/v2/markets"

_JUNK_PREFIXES      = ("KXMVECROSSCATEGORY",)
_CLOSE_WINDOWS_DAYS = (7, 30, 90, 180, 365, 730)
MIN_VOLUME_FP       = 50_000


def _fetch_kalshi_page(max_close_ts: int, cursor: str | None = None) -> dict:
    url = f"{KALSHI_MARKETS_URL}?status=open&limit=1000&max_close_ts={max_close_ts}"
    if cursor:
        url += f"&cursor={cursor}"
    req = urllib.request.Request(url, headers={"User-Agent": "kalshi-arb-dashboard"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read())


def _volume(m: dict) -> float:
    try:
        return float(m.get("volume_fp", 0) or 0)
    except (TypeError, ValueError):
        return 0.0


def fetch_liquid_tickers(limit: int = 400, pages_per_window: int = 2) -> List[str]:
    """
    Kalshi-based fallback: return up to `limit` open tickers sorted by volume,
    excluding synthetic shard markets. No auth required.
    """
    now  = int(time.time())
    seen: dict[str, dict] = {}

    try:
        for days in _CLOSE_WINDOWS_DAYS:
            max_ts = now + days * 86400
            cursor = None
            for _ in range(pages_per_window):
                data  = _fetch_kalshi_page(max_ts, cursor)
                batch = data.get("markets", [])
                for m in batch:
                    ticker = m.get("ticker", "")
                    if ticker and not ticker.startswith(_JUNK_PREFIXES):
                        seen[ticker] = m
                cursor = data.get("cursor")
                if not cursor or not batch:
                    break
    except Exception as exc:
        logger.warning("fetch_liquid_tickers: Kalshi REST call failed: %s", exc)
        if not seen:
            return []

    ranked   = sorted(seen.values(), key=_volume, reverse=True)
    filtered = [m for m in ranked if _volume(m) >= MIN_VOLUME_FP]
    tickers  = [m["ticker"] for m in filtered[:limit]]
    logger.info(
        "fetch_liquid_tickers: %d candidates, %d above volume_fp>=%d -> returning %d",
        len(seen), len(filtered), MIN_VOLUME_FP, len(tickers),
    )
    return tickers
