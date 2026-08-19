"""dashboard/feed_status.py — explain why the live feed is down.

The Synthesis client used to retry forever with only WARNING-level log lines,
so an expired API key looked the same as a quiet market. app.py shows the
message built here above every page whenever the feed is in a failed state.
"""
from __future__ import annotations

from typing import Any, Dict, Optional


def feed_error_message(health: Optional[Dict[str, Any]]) -> Optional[str]:
    """Return an error banner for a failed feed, or None when nothing is wrong.

    ``health`` is the dict from ``dashboard.ws_bridge.get_feed_health()``.
    "starting", "connecting", "ok" and "disabled" produce no banner (disabled
    already has its own sidebar note).
    """
    if not health:
        return None
    status = health.get("status")
    err = health.get("last_error")
    if status == "auth_failed":
        return (
            "Live feed down: Synthesis rejected the API key"
            + (f" ({err})" if err else "")
            + ". Generate a new key and update SYNTHESIS_SECRET_KEY in the "
            "Streamlit Cloud secrets and the GitHub Actions secrets, then reboot the app."
        )
    if status == "degraded":
        n = health.get("consecutive_failures") or 0
        return (
            f"Live feed down: the last {n} connection attempts to Synthesis ended "
            "without data. Last error: " + (err or "none reported") + ". Retrying automatically."
        )
    return None
