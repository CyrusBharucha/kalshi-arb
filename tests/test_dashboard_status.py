"""Unit tests for dashboard/status.py: one shared definition of live / stale / offline."""
from __future__ import annotations



from dashboard import status

NOW = 1_800_000_000.0


def ws(connected=True, last_age=5.0, mps=250.0, markets=9000):
    return {"connected": connected, "last_message_ts": (NOW - last_age) if last_age is not None else None,
            "messages_per_sec": mps, "markets_tracked": markets}


class TestFeed:
    def test_live(self):
        light = status.classify_feed(ws(), {}, True, NOW)
        assert (light.label, light.tone) == ("Live", "good")
        assert "250 msg/s" in light.detail

    def test_no_key(self):
        assert status.classify_feed({}, {}, False, NOW).label == "No API key"

    def test_auth_failure_beats_everything(self):
        light = status.classify_feed(ws(), {"status": "auth_failed", "last_error": "HTTP 401"}, True, NOW)
        assert (light.label, light.tone) == ("Key rejected", "bad")
        assert light.detail == "HTTP 401"

    def test_connected_but_silent_is_stalled(self):
        light = status.classify_feed(ws(last_age=300), {}, True, NOW)
        assert (light.label, light.tone) == ("Stalled", "warn")
        assert "300s" in light.detail

    def test_connected_never_messaged_is_stalled(self):
        light = status.classify_feed(ws(last_age=None), {}, True, NOW)
        assert light.label == "Stalled"
        assert light.detail == "no messages yet"

    def test_degraded(self):
        light = status.classify_feed(ws(connected=False), {"status": "degraded", "last_error": "reset"}, True, NOW)
        assert light.label == "Reconnecting"

    def test_connecting(self):
        assert status.classify_feed(ws(connected=False), {}, True, NOW).label == "Connecting"


class TestScanner:
    def test_ws_live_wins(self):
        assert status.classify_scanner(ws(), {}, NOW).label == "Scanning (L2)"

    def test_rest_live(self):
        rest = {"running": True, "last_ok_scan_ts": NOW - 30, "last_events_checked": 4200}
        light = status.classify_scanner({}, rest, NOW)
        assert (light.label, light.tone) == ("Scanning (REST)", "good")
        assert "4,200" in light.detail

    def test_rest_thread_alive_but_failing(self):
        rest = {"running": True, "last_ok_scan_ts": NOW - 3600}
        assert status.classify_scanner({}, rest, NOW).label == "REST failing"

    def test_rest_never_succeeded(self):
        assert status.classify_scanner({}, {"running": True, "last_ok_scan_ts": None}, NOW).tone == "bad"

    def test_stopped(self):
        assert status.classify_scanner({}, {}, NOW).label == "Stopped"


class TestStore:
    def test_neon(self):
        assert status.classify_store(True, True).label == "Neon Postgres"

    def test_configured_not_connected(self):
        assert status.classify_store(False, True).tone == "warn"

    def test_local(self):
        assert status.classify_store(False, False).label == "Local SQLite"


class TestSnapshotProperties:
    def test_any_live(self):
        snap = status.Snapshot(now=NOW, has_key=True, ws=ws(), rest={})
        assert snap.ws_live and snap.any_live and not snap.rest_live

    def test_nothing_live(self):
        snap = status.Snapshot(now=NOW, has_key=False)
        assert not snap.any_live

    def test_snapshot_runs_without_network(self):
        snap = status.snapshot()
        assert snap.feed.tone in ("good", "warn", "bad", "muted")


class TestSecrets:
    def test_env_wins(self, monkeypatch):
        monkeypatch.setenv("KX_TEST_SECRET", "  abc  ")
        assert status.get_secret("KX_TEST_SECRET") == "abc"

    def test_missing_is_empty(self, monkeypatch):
        monkeypatch.delenv("KX_TEST_MISSING", raising=False)
        assert status.get_secret("KX_TEST_MISSING") == ""

    def test_database_url_detection(self, monkeypatch):
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("NEON_DATABASE_URL", raising=False)
        assert status.database_url_configured() is False
        monkeypatch.setenv("NEON_DATABASE_URL", "postgresql://x")
        assert status.database_url_configured() is True

    def test_feed_error_without_feed_fix_is_none_or_str(self):
        msg = status.latest_feed_error()
        assert msg is None or isinstance(msg, str)
