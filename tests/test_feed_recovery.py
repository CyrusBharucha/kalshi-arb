"""
tests/test_feed_recovery.py
===========================
Covers the live-feed recovery fixes:
  * market cache freshness comes from the recorded fetch time, not file mtime
  * a rejected Synthesis key is surfaced (not retried silently)
  * the WebSocket client only resets backoff once data actually arrives
  * the REST scanner paginates past the old 4,000-event cap and writes status
  * the Synthesis scanner writes status and fails loudly on auth errors
  * commit_scan_results decides correctly when to commit
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load_script(name: str):
    spec = importlib.util.spec_from_file_location(f"_script_{name}", ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# market_discovery cache
# ---------------------------------------------------------------------------
@pytest.fixture
def md(tmp_path, monkeypatch):
    from dashboard import market_discovery as m
    monkeypatch.setattr(m, "_SYNTHESIS_CACHE_PATH", tmp_path / "cache.json")
    monkeypatch.setenv("SYNTHESIS_SECRET_KEY", "test-key")
    m.last_discovery_status.update(source="none", error=None, auth_failed=False)
    return m


def _resp(status=200, payload=None):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = payload if payload is not None else {"response": []}
    r.raise_for_status.side_effect = None if status < 400 else Exception(f"HTTP {status}")
    return r


def _pages(*batches):
    """requests.get side effect: one Synthesis page per call, then empty."""
    seq = [_resp(payload={"response": b}) for b in batches] + [_resp(payload={"response": []})]
    return MagicMock(side_effect=seq)


def _event(eid, *tickers):
    return {"event": {"event_id": eid}, "markets": [{"market_id": t, "open_interest": 1} for t in tickers]}


class TestCacheFreshness:
    def test_legacy_cache_without_fetch_time_is_expired(self, md):
        md._SYNTHESIS_CACHE_PATH.write_text(json.dumps({"tickers": ["A"], "event_groups": {}}))
        c = md.read_cache()
        assert c["fetched_at"] is None
        assert md.cache_age_hours(c["fetched_at"]) == float("inf")

    def test_age_ignores_file_mtime(self, md):
        # A fresh checkout resets mtime to now; the recorded fetch time must win.
        old = time.time() - 90 * 86400
        md.write_cache(["A"], {}, fetched_at=old)
        assert md.cache_age_hours(md.read_cache()["fetched_at"]) > 24 * 80

    def test_write_cache_round_trip(self, md):
        md.write_cache(["A", "B"], {"E": ["A", "B"]})
        c = md.read_cache()
        assert c["tickers"] == ["A", "B"] and c["event_groups"] == {"E": ["A", "B"]}
        assert md.cache_age_hours(c["fetched_at"]) < 0.01
        info = md.get_cache_info()
        assert info["exists"] and info["size"] == 2 and info["age_h"] == 0.0

    def test_fresh_cache_skips_fetch(self, md):
        md.write_cache(["KXFOO-27-A"], {"E": ["KXFOO-27-A"]})
        with patch("requests.get") as g:
            tickers, groups = md.fetch_synthesis_markets()
        g.assert_not_called()
        assert tickers == ["KXFOO-27-A"]
        assert md.last_discovery_status["source"] == "cache"

    def test_legacy_cache_triggers_fetch_and_records_fetch_time(self, md):
        md._SYNTHESIS_CACHE_PATH.write_text(json.dumps({"tickers": ["OLD"], "event_groups": {}}))
        with patch("requests.get", _pages([_event("E1", "NEW1", "NEW2")])):
            tickers, groups = md.fetch_synthesis_markets()
        assert tickers == ["NEW1", "NEW2"]
        c = md.read_cache()
        assert c["tickers"] == ["NEW1", "NEW2"] and c["fetched_at"] is not None
        assert md.last_discovery_status["source"] == "api"

    def test_old_big_cache_does_not_override_smaller_complete_fetch(self, md):
        # Months-old cache lists many settled markets; a complete fresh fetch
        # with fewer tickers is correct and must be used.
        md.write_cache([f"OLD{i}" for i in range(100)], {}, fetched_at=time.time() - 30 * 86400)
        with patch("requests.get", _pages([_event("E1", "NEW1")])):
            tickers, _ = md.fetch_synthesis_markets()
        assert tickers == ["NEW1"]

    def test_auth_failure_is_recorded_and_not_retried(self, md):
        md._SYNTHESIS_CACHE_PATH.write_text(json.dumps(
            {"tickers": ["KXA-26SEP01-X", "KXB-27-Y"], "event_groups": {"E": ["KXA-26SEP01-X", "KXB-27-Y"]}}))
        g = MagicMock(return_value=_resp(status=401))
        with patch("requests.get", g):
            tickers, groups = md.fetch_synthesis_markets()
        assert g.call_count == 1                      # no pointless retries
        st = md.last_discovery_status
        assert st["auth_failed"] is True and "401" in st["error"]
        assert st["source"] == "stale_cache"
        assert tickers == ["KXB-27-Y"]                # expired Sept market pruned
        assert groups == {"E": ["KXB-27-Y"]}

    def test_no_key(self, md, monkeypatch):
        monkeypatch.delenv("SYNTHESIS_SECRET_KEY")
        assert md.fetch_synthesis_markets() == ([], {})
        assert "not set" in md.last_discovery_status["error"]


class TestTickerDate:
    def test_past_and_future(self):
        from dashboard.market_discovery import ticker_date_is_past
        today = datetime(2026, 12, 9, tzinfo=timezone.utc)
        assert ticker_date_is_past("INXU-26SEP30-B5600", today)
        assert not ticker_date_is_past("KXINXY-26DEC31H1600-B8100", today)
        assert not ticker_date_is_past("KXNBA-27-LAL", today)     # no day → keep

    def test_kalshi_fallback_uses_current_host(self):
        from dashboard.market_discovery import KALSHI_MARKETS_URL
        assert "api.elections.kalshi.com" in KALSHI_MARKETS_URL


# ---------------------------------------------------------------------------
# SynthesisWebSocketClient health
# ---------------------------------------------------------------------------
@pytest.fixture
def client():
    from engine.feeds.synthesis_live import SynthesisWebSocketClient
    return SynthesisWebSocketClient(api_secret="k", cache=MagicMock(), markets=["A"])


class _BadStatus(Exception):
    def __init__(self, code):
        super().__init__(f"Handshake status {code}")
        self.status_code = code


class TestClientHealth:
    def test_handshake_401_marks_auth_failed(self, client):
        client._on_error(None, _BadStatus(401))
        h = client.health()
        assert h["auth_failed"] and h["status"] == "auth_failed"
        assert "401" in h["last_error"]

    def test_open_alone_does_not_reset_backoff(self, client):
        client._reconnect_delay = 80
        client._on_open(MagicMock())
        assert client._reconnect_delay == 80
        assert client.stats["connected"] is True

    def test_first_data_resets_backoff_and_failures(self, client):
        client._reconnect_delay = 80
        client._stats["consecutive_failures"] = 4
        client._stats["auth_failed"] = True
        client._on_open(MagicMock())
        client._on_message(None, json.dumps({"response": {"orderbooks": []}}))
        assert client._reconnect_delay == 5
        assert client.stats["consecutive_failures"] == 0
        assert client.stats["auth_failed"] is False
        assert client.health()["status"] == "ok"

    def test_server_error_message_is_recorded(self, client):
        client._on_message(None, json.dumps({"success": False, "error": "Unauthorized: invalid API key"}))
        assert client.stats["auth_failed"] is True
        assert "Unauthorized" in client.stats["last_error"]

    def test_dead_connections_escalate_to_degraded(self, client):
        from engine.feeds import synthesis_live as sl
        calls = {"n": 0}

        def fake_connect():
            calls["n"] += 1
            if calls["n"] >= sl.FAILURE_ESCALATE_AT:
                client._running.clear()

        client._connect_once = fake_connect
        client._wake.wait = lambda _d: None
        client._running.set()
        client._run_loop()
        # The last call stops the loop before it is counted.
        assert client.stats["consecutive_failures"] == sl.FAILURE_ESCALATE_AT - 1
        assert client.health()["status"] != "degraded"
        client._stats["consecutive_failures"] += 1
        assert client.health()["status"] == "degraded"

    def test_auth_failure_uses_long_retry_delay(self, client):
        from engine.feeds import synthesis_live as sl
        waits = []

        def fake_connect():
            client._stats["auth_failed"] = True
        client._connect_once = fake_connect

        def fake_wait(d):
            waits.append(d)
            client._running.clear()
        client._wake.wait = fake_wait
        client._running.set()
        client._run_loop()
        assert waits == [sl.AUTH_RETRY_DELAY]


class TestFeedStatusBanner:
    def test_messages(self):
        from dashboard.feed_status import feed_error_message
        assert feed_error_message(None) is None
        assert feed_error_message({"status": "ok"}) is None
        assert feed_error_message({"status": "connecting"}) is None
        m = feed_error_message({"status": "auth_failed", "last_error": "HTTP 401"})
        assert "rejected the API key" in m and "HTTP 401" in m
        m = feed_error_message({"status": "degraded", "consecutive_failures": 4, "last_error": "timeout"})
        assert "4 connection attempts" in m and "timeout" in m

    def test_get_feed_health_without_client(self, monkeypatch):
        import dashboard.ws_bridge as wsb
        monkeypatch.setattr(wsb, "_client", None)
        monkeypatch.delenv("SYNTHESIS_SECRET_KEY", raising=False)
        assert wsb.get_feed_health()["status"] == "disabled"
        monkeypatch.setenv("SYNTHESIS_SECRET_KEY", "k")
        assert wsb.get_feed_health()["status"] in ("starting", "auth_failed")


# ---------------------------------------------------------------------------
# REST scanner
# ---------------------------------------------------------------------------
class TestRestScanner:
    def test_paginates_past_old_4000_cap(self):
        mod = _load_script("rest_scan_and_commit")
        pages = [{"events": [{"event_ticker": f"E{p}-{i}"} for i in range(200)],
                  "cursor": f"c{p}" if p < 34 else ""} for p in range(35)]
        with patch.object(mod, "_fetch_json", side_effect=pages):
            events, complete = mod._discover_events()
        assert len(events) == 7000 and complete

    def test_pagination_failure_is_partial(self):
        mod = _load_script("rest_scan_and_commit")
        pages = [{"events": [{"event_ticker": "A"}], "cursor": "c1"}, None]
        with patch.object(mod, "_fetch_json", side_effect=pages):
            events, complete = mod._discover_events()
        assert len(events) == 1 and not complete

    def test_writes_status_with_zero_arbs(self, tmp_path):
        mod = _load_script("rest_scan_and_commit")
        mod.STATUS_FILE = tmp_path / "status.json"
        mod.OUTPUT_FILE = tmp_path / "log.jsonl"
        with patch.object(mod, "_discover_events", return_value=([{"event_ticker": "X", "markets": []}], True)):
            assert mod.main() == 0
        st = json.loads(mod.STATUS_FILE.read_text())
        assert st["status"] == "ok" and st["events"] == 1 and st["verified_arbs"] == 0
        assert not mod.OUTPUT_FILE.exists()

    def test_no_events_fails_and_writes_status(self, tmp_path):
        mod = _load_script("rest_scan_and_commit")
        mod.STATUS_FILE = tmp_path / "status.json"
        with patch.object(mod, "_discover_events", return_value=([], False)):
            assert mod.main() == 1
        assert json.loads(mod.STATUS_FILE.read_text())["status"] == "error"


# ---------------------------------------------------------------------------
# Synthesis scanner (scripts/scan_and_commit.py)
# ---------------------------------------------------------------------------
class TestSynthesisScanner:
    def _mod(self, tmp_path):
        mod = _load_script("scan_and_commit")
        mod.STATUS_FILE = tmp_path / "status.json"
        mod.OUTPUT_FILE = tmp_path / "log.jsonl"
        return mod

    def test_missing_key(self, tmp_path, monkeypatch):
        mod = self._mod(tmp_path)
        monkeypatch.delenv("SYNTHESIS_SECRET_KEY", raising=False)
        assert mod.main() == 1
        assert "not set" in json.loads(mod.STATUS_FILE.read_text())["error"]

    def test_rejected_key_fails_with_auth_status(self, tmp_path, monkeypatch):
        mod = self._mod(tmp_path)
        monkeypatch.setenv("SYNTHESIS_SECRET_KEY", "bad")
        with patch.object(mod, "_fetch_synthesis_tickers", side_effect=mod.SynthesisAuthError("HTTP 401")):
            assert mod.main() == 2
        assert json.loads(mod.STATUS_FILE.read_text())["status"] == "auth_failed"

    def test_rest_401_raises(self, tmp_path):
        mod = self._mod(tmp_path)
        if not mod._HAS_REQUESTS:
            pytest.skip("requests not installed")
        with patch.object(mod._req, "get", return_value=_resp(status=401)):
            with pytest.raises(mod.SynthesisAuthError):
                mod._fetch_synthesis_tickers("bad")

    def test_no_books_fails(self, tmp_path, monkeypatch):
        mod = self._mod(tmp_path)
        monkeypatch.setenv("SYNTHESIS_SECRET_KEY", "k")
        fake = MagicMock(books_seen=0, auth_failed=False, errors=["timeout"])
        fake.run.return_value = []
        with patch.object(mod, "_fetch_synthesis_tickers", return_value=["A"]), \
             patch.object(mod, "Scanner", return_value=fake):
            assert mod.main() == 3
        st = json.loads(mod.STATUS_FILE.read_text())
        assert st["status"] == "error" and "timeout" in st["error"]

    def test_ok_run_with_no_arbs_writes_status(self, tmp_path, monkeypatch):
        mod = self._mod(tmp_path)
        monkeypatch.setenv("SYNTHESIS_SECRET_KEY", "k")
        fake = MagicMock(books_seen=500, auth_failed=False, errors=[])
        fake.run.return_value = []
        with patch.object(mod, "_fetch_synthesis_tickers", return_value=["A"]), \
             patch.object(mod, "Scanner", return_value=fake):
            assert mod.main() == 0
        st = json.loads(mod.STATUS_FILE.read_text())
        assert st["status"] == "ok" and st["books_seen"] == 500 and st["arbs"] == 0

    def test_ws_handshake_401_sets_auth_failed(self, tmp_path):
        mod = self._mod(tmp_path)
        s = mod.Scanner("k", ["A"])
        s._on_error(None, _BadStatus(403))
        assert s.auth_failed


# ---------------------------------------------------------------------------
# commit_scan_results
# ---------------------------------------------------------------------------
class TestCommitDecision:
    def setup_method(self):
        self.mod = _load_script("commit_scan_results")
        self.now = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)

    def _st(self, status="ok", hours_ago=0.0):
        return {"status": status, "run_at": (self.now - timedelta(hours=hours_ago)).isoformat()}

    def test_new_arbs_always_commit(self):
        ok, _ = self.mod.should_commit(["{}"], self._st(), self._st(), 6, self.now)
        assert ok

    def test_status_change_commits(self):
        ok, why = self.mod.should_commit([], self._st("auth_failed"), self._st("ok", 0.1), 6, self.now)
        assert ok and "auth_failed" in why

    def test_quiet_run_skips_until_heartbeat(self):
        assert not self.mod.should_commit([], self._st(), self._st("ok", 1), 6, self.now)[0]
        assert self.mod.should_commit([], self._st(), self._st("ok", 7), 6, self.now)[0]

    def test_first_status_commits(self):
        assert self.mod.should_commit([], self._st(), None, 6, self.now)[0]


class TestCommitPushRace:
    """End-to-end against a local bare remote: a concurrent push must not lose data."""

    def _git(self, cwd, *args):
        return subprocess.run(["git", *args], cwd=cwd, check=True, text=True, capture_output=True).stdout

    def test_rebases_over_concurrent_push(self, tmp_path, monkeypatch):
        remote = tmp_path / "remote.git"
        self._git(tmp_path, "init", "--bare", "-b", "master", str(remote))
        a, b = tmp_path / "a", tmp_path / "b"
        for d in (a, b):
            self._git(tmp_path, "clone", "-q", str(remote), str(d))
            self._git(d, "config", "user.email", "t@example.com")
            self._git(d, "config", "user.name", "t")
            self._git(d, "checkout", "-q", "-B", "master")
        (a / "data").mkdir()
        (a / "data" / "log.jsonl").write_text('{"n": 0}\n')
        self._git(a, "add", ".")
        self._git(a, "commit", "-qm", "init")
        self._git(a, "push", "-q", "origin", "master")
        self._git(b, "pull", "-q", "origin", "master")

        # Job A appends and pushes first.
        with open(a / "data" / "log.jsonl", "a") as fh:
            fh.write('{"n": "a"}\n')
        self._git(a, "commit", "-qam", "a")
        self._git(a, "push", "-q", "origin", "master")

        # Job B (stale checkout) appends and writes status, then commits via the script.
        with open(b / "data" / "log.jsonl", "a") as fh:
            fh.write('{"n": "b"}\n')
        (b / "data" / "status.json").write_text(json.dumps({"status": "ok", "run_at": "2026-12-09T00:00:00+00:00"}))
        monkeypatch.chdir(b)
        monkeypatch.setenv("GITHUB_REF_NAME", "master")
        mod = _load_script("commit_scan_results")
        assert mod.main(["--label", "t", "--log", "data/log.jsonl", "--status", "data/status.json"]) == 0

        self._git(a, "pull", "-q", "origin", "master")
        lines = (a / "data" / "log.jsonl").read_text().splitlines()
        assert lines == ['{"n": 0}', '{"n": "a"}', '{"n": "b"}']
        assert (a / "data" / "status.json").exists()
