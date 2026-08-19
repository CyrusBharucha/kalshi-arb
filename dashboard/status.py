"""
dashboard/status.py
===================
One place that answers "what is live right now?" for every page.

Before this module the sidebar, Overview and System pages each computed feed /
database / scanner status their own way and disagreed (e.g. the sidebar said
"READY" while the Overview said "Neon connecting"). ``snapshot()`` gathers the
raw signals once per rerun and ``classify_*`` turns them into labels; the
classifiers are pure so they are unit tested.
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from dashboard.freshness import REST_SILENT_AFTER_S, WS_SILENT_AFTER_S

_log = logging.getLogger(__name__)


# -- Secrets -----------------------------------------------------------------------

def bridge_secrets() -> None:
    """Copy Streamlit secrets (top level and one nested level) into os.environ.

    Lower layers (live_arb_store, database.repository, the WS client) read
    os.environ, so this must run before they are imported. Existing env vars win.
    """
    try:
        import streamlit as st
        items = list(st.secrets.items())
    except Exception:
        return  # no secrets.toml: normal for local runs
    for key, value in items:
        if isinstance(value, str):
            os.environ.setdefault(key, value)
        elif hasattr(value, "items"):
            for nk, nv in value.items():
                if isinstance(nv, str):
                    os.environ.setdefault(nk, nv)


def get_secret(name: str) -> str:
    """Return a configured secret (env first, then st.secrets), or ''."""
    val = os.environ.get(name, "").strip()
    if val:
        return val
    try:
        import streamlit as st
        val = str(st.secrets.get(name, "") or "").strip()
        if val:
            return val
        for section in st.secrets.values():
            if hasattr(section, "get"):
                val = str(section.get(name, "") or "").strip()
                if val:
                    return val
    except Exception:
        _log.debug("st.secrets unavailable", exc_info=True)  # no secrets.toml locally
    return ""


def database_url_configured() -> bool:
    return bool(get_secret("DATABASE_URL") or get_secret("NEON_DATABASE_URL"))


# -- Status model -------------------------------------------------------------------

@dataclass(frozen=True)
class Light:
    """A labelled traffic light: tone is good / warn / bad / muted."""
    label: str
    tone: str
    detail: str = ""


@dataclass
class Snapshot:
    now: float
    has_key: bool
    ws: Dict[str, Any] = field(default_factory=dict)
    ws_health: Dict[str, Any] = field(default_factory=dict)
    rest: Dict[str, Any] = field(default_factory=dict)
    neon_ok: bool = False
    neon_configured: bool = False
    feed: Light = Light("Offline", "bad")
    scanner: Light = Light("Offline", "bad")
    store: Light = Light("Local", "warn")

    @property
    def ws_live(self) -> bool:
        return ws_is_live(self.ws, self.now)

    @property
    def rest_live(self) -> bool:
        return rest_is_live(self.rest, self.now)

    @property
    def any_live(self) -> bool:
        return self.ws_live or self.rest_live


def ws_is_live(ws: Dict[str, Any], now: float) -> bool:
    last = ws.get("last_message_ts") or 0
    return bool(ws.get("connected")) and bool(last) and (now - float(last)) < WS_SILENT_AFTER_S


def rest_is_live(rest: Dict[str, Any], now: float) -> bool:
    last = rest.get("last_ok_scan_ts") or 0
    return bool(rest.get("running")) and bool(last) and (now - float(last)) < REST_SILENT_AFTER_S


def classify_feed(ws: Dict[str, Any], ws_health: Dict[str, Any], has_key: bool, now: float) -> Light:
    """Status of the Synthesis WebSocket L2 feed."""
    health_status = (ws_health or {}).get("status")
    if health_status == "auth_failed":
        return Light("Key rejected", "bad", (ws_health or {}).get("last_error") or "")
    if not has_key:
        return Light("No API key", "muted", "Set SYNTHESIS_SECRET_KEY to enable the L2 feed")
    if ws_is_live(ws, now):
        mps = float(ws.get("messages_per_sec") or 0)
        return Light("Live", "good", f"{mps:,.0f} msg/s · {int(ws.get('markets_tracked') or 0):,} books")
    if ws.get("connected"):
        last = ws.get("last_message_ts")
        detail = f"silent for {int(now - float(last))}s" if last else "no messages yet"
        return Light("Stalled", "warn", detail)
    if health_status == "degraded":
        return Light("Reconnecting", "warn", (ws_health or {}).get("last_error") or "")
    return Light("Connecting", "warn", "waiting for first message")


def classify_scanner(ws: Dict[str, Any], rest: Dict[str, Any], now: float) -> Light:
    """Status of arbitrage detection as a whole (WS scanner and REST fallback)."""
    if ws_is_live(ws, now):
        return Light("Scanning (L2)", "good", "event-driven, 1s tick on order book deltas")
    if rest_is_live(rest, now):
        n = int(rest.get("last_events_checked") or 0)
        return Light("Scanning (REST)", "good", f"{n:,} events last pass" if n else "polling Kalshi REST")
    if rest.get("running"):
        return Light("REST failing", "bad", "scanner thread up, no successful scan in 10 min")
    return Light("Stopped", "bad", "no scanner running")


def classify_store(neon_ok: bool, neon_configured: bool) -> Light:
    if neon_ok:
        return Light("Neon Postgres", "good", "detections persist across restarts")
    if neon_configured:
        return Light("Neon connecting", "warn", "using local SQLite until Postgres answers")
    return Light("Local SQLite", "muted", "DATABASE_URL not set; detections kept in dashboard/live_arbs.db")


def snapshot() -> Snapshot:
    """Collect status from the in-process feed, REST scanner and store. Cheap: no network."""
    now = time.time()
    ws: Dict[str, Any] = {}
    ws_health: Dict[str, Any] = {}
    rest: Dict[str, Any] = {}
    try:
        from dashboard.live_state import get_live_state
        ws = get_live_state().get_stats()
    except Exception:
        _log.debug("live state unavailable", exc_info=True)
    try:
        from dashboard import ws_bridge
        getter = getattr(ws_bridge, "get_feed_health", None)  # added by the feed-fix patch
        if getter:
            ws_health = getter() or {}
    except Exception:
        _log.debug("feed health unavailable", exc_info=True)
    try:
        from dashboard.rest_scanner import get_status
        rest = get_status()
    except Exception:
        _log.debug("rest scanner status unavailable", exc_info=True)

    neon_ok = False
    try:
        import dashboard.live_arb_store as store
        neon_ok = bool(getattr(store, "_pg_ok", False) or getattr(store, "_pg_engine", None))
    except Exception:
        _log.debug("live_arb_store unavailable", exc_info=True)
    neon_configured = database_url_configured()
    has_key = bool(get_secret("SYNTHESIS_SECRET_KEY"))

    return Snapshot(
        now=now, has_key=has_key, ws=ws, ws_health=ws_health, rest=rest,
        neon_ok=neon_ok, neon_configured=neon_configured,
        feed=classify_feed(ws, ws_health, has_key, now),
        scanner=classify_scanner(ws, rest, now),
        store=classify_store(neon_ok, neon_configured),
    )


def latest_feed_error() -> Optional[str]:
    """Banner text when the feed is in a failed state (requires the feed-fix patch)."""
    try:
        from dashboard import ws_bridge
        from dashboard.feed_status import feed_error_message  # type: ignore[import-not-found]
    except ImportError:
        return None  # feed-fix patch not applied yet
    getter = getattr(ws_bridge, "get_feed_health", None)
    if getter is None:
        return None
    try:
        return feed_error_message(getter())
    except Exception:
        _log.warning("feed health check failed", exc_info=True)
        return None
