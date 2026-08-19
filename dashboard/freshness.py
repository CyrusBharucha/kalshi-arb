"""dashboard/freshness.py — tell the viewer how old the data on screen is.

When the WebSocket feed and REST scanner are both down, every page falls back to
stored detections. Without a warning those look live even when they are weeks
old, so app.py shows the banner built here above every page.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

STALE_AFTER_S = 3600  # stored data older than this, with no live feed, is "stale"


WS_SILENT_AFTER_S = 120     # connected socket with no message for this long is dead
REST_SILENT_AFTER_S = 600   # REST scanner with no completed scan for this long is dead


def feed_is_live(
    ws_connected: bool,
    ws_last_message_ts: Optional[float],
    rest_running: bool,
    rest_last_scan_ts: Optional[float],
    now_ts: Optional[float] = None,
) -> bool:
    """True only when a feed has actually delivered data recently.

    A running thread is not enough: the REST scanner thread can be alive while
    every request fails, and a socket can stay "connected" after it goes quiet.
    """
    now_ts = now_ts if now_ts is not None else datetime.now(timezone.utc).timestamp()
    if ws_connected and ws_last_message_ts and now_ts - ws_last_message_ts < WS_SILENT_AFTER_S:
        return True
    if rest_running and rest_last_scan_ts and now_ts - rest_last_scan_ts < REST_SILENT_AFTER_S:
        return True
    return False


def staleness_message(
    newest_ts: Optional[float],
    feed_live: bool,
    now_ts: Optional[float] = None,
    stale_after_s: int = STALE_AFTER_S,
) -> Optional[str]:
    """Return a warning to show, or None when the data is live or fresh.

    newest_ts: unix time of the newest stored detection (None = no data at all).
    feed_live: True when the WebSocket feed or REST scanner is running.
    """
    if feed_live:
        return None
    if newest_ts is None:
        return "Live feed offline and no stored detections found. Nothing on this page is live."
    now_ts = now_ts if now_ts is not None else datetime.now(timezone.utc).timestamp()
    age_s = max(0.0, now_ts - newest_ts)
    if age_s < stale_after_s:
        return None
    from dashboard.fmt import datefmt
    when = datetime.fromtimestamp(newest_ts, tz=timezone.utc).strftime(datefmt("%b %-d, %Y %H:%M UTC"))
    return (
        f"Live feed offline. Showing stored data only: the newest detection is from "
        f"{when} ({_fmt_age(age_s)} old). Nothing on this page is live."
    )


def _fmt_age(age_s: float) -> str:
    if age_s < 86400:
        hours = int(age_s // 3600)
        return f"{hours} hour" + ("" if hours == 1 else "s")
    days = int(age_s // 86400)
    return f"{days} day" + ("" if days == 1 else "s")
