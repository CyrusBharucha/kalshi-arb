"""Unit tests for dashboard/fmt.py: formatting helpers and the strategy registry."""
from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import pytest

from dashboard import fmt
from dashboard.styles import OTHER_COLOR, STRATEGY_COLORS


class TestStrategyRegistry:
    def test_five_strategies_from_resume(self):
        assert set(fmt.STRATEGIES) == {
            "yes_no_complement", "collectively_exhaustive", "mutually_exclusive",
            "threshold_order", "superset",
        }

    def test_order_covers_every_strategy_once(self):
        assert sorted(fmt.STRATEGY_ORDER) == sorted(fmt.STRATEGIES)

    def test_complement_is_not_executable(self):
        assert fmt.STRATEGIES["yes_no_complement"].executable is False

    @pytest.mark.parametrize("alias,key", [
        ("ce", "collectively_exhaustive"), ("ME", "mutually_exclusive"), ("th", "threshold_order"),
        ("ync", "yes_no_complement"), ("superset", "superset"),
    ])
    def test_aliases_resolve(self, alias, key):
        assert fmt.strategy(alias).key == key

    def test_unknown_strategy_gets_generic_entry(self):
        s = fmt.strategy("calendar_spread")
        assert s.name == "Calendar spread"
        assert s.color == OTHER_COLOR
        assert s.executable is False

    def test_empty_strategy(self):
        assert fmt.strategy(None).name == "Unknown"

    def test_colors_are_fixed_per_strategy(self):
        for key, s in fmt.STRATEGIES.items():
            assert s.color == STRATEGY_COLORS[key]

    def test_codes_unique(self):
        codes = [s.code for s in fmt.STRATEGIES.values()]
        assert len(codes) == len(set(codes))


class TestNumbers:
    @pytest.mark.parametrize("v,signed,out", [
        (2.5, False, "2.5¢"), (2.5, True, "+2.5¢"), (-3.5, True, "−3.5¢"), (0, True, "+0.0¢"),
    ])
    def test_cents(self, v, signed, out):
        assert fmt.cents(v, signed=signed) == out

    @pytest.mark.parametrize("bad", [None, "x", float("nan"), float("inf")])
    def test_cents_bad_input_is_dash(self, bad):
        assert fmt.cents(bad) == fmt.EM_DASH

    def test_dollars_to_cents(self):
        assert fmt.dollars_to_cents(0.455) == "45.5¢"

    def test_pct(self):
        assert fmt.pct(0.123) == "12.3%"
        assert fmt.pct(-0.05, signed=True) == "−5.0%"

    def test_pp(self):
        assert fmt.pp(0.052) == "+5.2 pp"
        assert fmt.pp(-0.01) == "−1.0 pp"

    @pytest.mark.parametrize("v,out", [(999, "999"), (12_345, "12.3k"), (2_100_000, "2.1M"), (3e9, "3.0B")])
    def test_compact(self, v, out):
        assert fmt.compact(v) == out

    def test_integer(self):
        assert fmt.integer(1234.6) == "1,235"
        assert fmt.integer(None) == fmt.EM_DASH

    @pytest.mark.parametrize("n,out", [(1, "1 event"), (0, "0 events"), (1204, "1,204 events")])
    def test_plural(self, n, out):
        assert fmt.plural(n, "event") == out

    def test_plural_irregular(self):
        assert fmt.plural(2, "expiry", "expiries") == "2 expiries"

    def test_rate(self):
        assert fmt.rate(312.4) == "312/s"
        assert fmt.rate(2.25) == "2.2/s" or fmt.rate(2.25) == "2.3/s"


class TestTime:
    def test_to_ts_variants(self):
        dt = datetime(2026, 11, 2, 6, 9, tzinfo=timezone.utc)
        expected = dt.timestamp()
        assert fmt.to_ts(dt) == expected
        assert fmt.to_ts("2026-11-02T06:09:00Z") == expected
        assert fmt.to_ts(pd.Timestamp(dt)) == expected
        assert fmt.to_ts(expected) == expected

    def test_to_ts_naive_datetime_is_utc(self):
        naive = datetime(2026, 11, 2, 6, 9)
        assert fmt.to_ts(naive) == datetime(2026, 11, 2, 6, 9, tzinfo=timezone.utc).timestamp()

    @pytest.mark.parametrize("bad", [None, "", "not a date", 0, -5])
    def test_to_ts_bad(self, bad):
        assert fmt.to_ts(bad) is None

    @pytest.mark.parametrize("s,out", [(42, "42s"), (125, "2m"), (7300, "2h"), (200000, "2d")])
    def test_age(self, s, out):
        assert fmt.age(s) == out

    def test_ago_recent_and_old(self):
        now = datetime(2026, 12, 9, tzinfo=timezone.utc).timestamp()
        assert fmt.ago(now - 180, now=now) == "3m ago"
        assert fmt.ago(now - 2, now=now) == "just now"
        assert fmt.ago(now - 37 * 86400, now=now) == "Nov 2, 2026"

    def test_ago_future_is_just_now(self):
        now = 1_000_000.0
        assert fmt.ago(now + 30, now=now) == "just now"

    @pytest.mark.parametrize("s,out", [(95, "1m 35s"), (7322, "2h 2m"), (190000, "2d 4h"), (5, "5s")])
    def test_duration(self, s, out):
        assert fmt.duration(s) == out


class TestTickers:
    @pytest.mark.parametrize("ticker,event", [
        ("KXFED-26DEC-T3.75", "KXFED-26DEC"),
        ("KXNEXTSTATE-29", "KXNEXTSTATE-29"),
        ("KXWTI-26DEC10-T57.99 / KXWTI-26DEC10-T58.99", "KXWTI-26DEC10"),
        ("KXGDP-26-T2 (3 legs)", "KXGDP-26"),
        ("", ""),
    ])
    def test_event_of(self, ticker, event):
        assert fmt.event_of(ticker) == event

    def test_series_and_url(self):
        assert fmt.series_of("KXFED-26DEC-T3.75") == "KXFED"
        assert fmt.kalshi_url("KXFED-26DEC-T3.75") == "https://kalshi.com/markets/kxfed"
        assert fmt.kalshi_url("") == "https://kalshi.com/markets"
