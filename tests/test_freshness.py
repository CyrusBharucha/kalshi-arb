"""Tests for dashboard.freshness (stale-data banner) and net-edge filtering."""
from datetime import datetime, timezone


from dashboard.freshness import feed_is_live, staleness_message

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc).timestamp()


def test_live_feed_never_warns():
    assert staleness_message(newest_ts=NOW - 10 * 86400, feed_live=True, now_ts=NOW) is None


def test_recent_data_does_not_warn():
    assert staleness_message(newest_ts=NOW - 600, feed_live=False, now_ts=NOW) is None


def test_old_data_warns_with_date_and_age():
    nov2 = datetime(2026, 11, 2, 15, 30, tzinfo=timezone.utc).timestamp()
    msg = staleness_message(newest_ts=nov2, feed_live=False, now_ts=NOW)
    assert msg is not None
    assert "Nov 2, 2026" in msg
    assert "36 days old" in msg


def test_hours_old_formatting():
    msg = staleness_message(newest_ts=NOW - 3 * 3600, feed_live=False, now_ts=NOW)
    assert "3 hours old" in msg


def test_no_data_warns():
    msg = staleness_message(newest_ts=None, feed_live=False, now_ts=NOW)
    assert msg and "no stored detections" in msg


def test_feed_live_requires_recent_data():
    # thread alive but never completed a scan -> not live
    assert not feed_is_live(False, None, True, None, now_ts=NOW)
    # REST scan 30s ago -> live
    assert feed_is_live(False, None, True, NOW - 30, now_ts=NOW)
    # socket "connected" but silent for 10 minutes -> not live
    assert not feed_is_live(True, NOW - 600, False, None, now_ts=NOW)
    # socket with a message 5s ago -> live
    assert feed_is_live(True, NOW - 5, False, None, now_ts=NOW)
