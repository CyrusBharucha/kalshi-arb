"""Unit tests for the cross-asset layer (dashboard/cross_asset.py) and Kalshi REST parsing."""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from dashboard import cross_asset as ca
from dashboard import kalshi_public as kp
from engine.fees import kalshi_taker_fee

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)


class TestModels:
    def test_lognormal_at_the_money_slightly_below_half(self):
        # zero drift => median below forward, so P(S_T > S_0) < 0.5
        p = ca.lognormal_above(100, 100, 0.3, 0.25)
        assert 0.45 < p < 0.5

    def test_lognormal_monotone_in_strike(self):
        ps = [ca.lognormal_above(60, k, 0.35, 30 / 365) for k in range(50, 71)]
        assert all(a >= b for a, b in zip(ps, ps[1:]))

    def test_lognormal_expired(self):
        assert ca.lognormal_above(60, 55, 0.3, 0) == 1.0
        assert ca.lognormal_above(60, 65, 0.3, 0) == 0.0

    def test_lognormal_bad_inputs(self):
        assert math.isnan(ca.lognormal_above(0, 50, 0.3, 0.1))

    def test_matches_probability_engine(self):
        """Same BSM digital as analysis.probability_engine (the original resume model)."""
        from engine.analysis.probability_engine import fx_threshold_probability
        assert ca.lognormal_above(0.73, 0.74, 0.06, 45 / 365) == pytest.approx(
            fx_threshold_probability(0.73, 0.74, 45, 0.06, "above"), abs=1e-3)

    def test_normal_above(self):
        assert ca.normal_above(3.75, 3.75, 0.25) == pytest.approx(0.5)
        assert ca.normal_above(3.75, 3.25, 0.25) > 0.97
        assert ca.normal_above(3.75, 4.0, 0) == 0.0

    def test_rate_sigma_scales_with_meetings(self):
        assert ca.rate_sigma(1 / 365) == pytest.approx(0.25)
        assert ca.rate_sigma(0.5) == pytest.approx(0.25 * 2)   # ~4 meetings


class TestContractProbability:
    above = staticmethod(lambda k: max(0.0, min(1.0, (10 - k) / 10)))

    def test_greater(self):
        assert ca.contract_probability("greater", 4, None, self.above) == pytest.approx(0.6)

    def test_less(self):
        assert ca.contract_probability("less_or_equal", None, 4, self.above) == pytest.approx(0.4)

    def test_between(self):
        assert ca.contract_probability("between", 2, 4, self.above) == pytest.approx(0.2)

    def test_unusable(self):
        assert ca.contract_probability("between", 4, 2, self.above) is None
        assert ca.contract_probability("structured", 1, 2, self.above) is None
        assert ca.contract_probability("greater", None, None, self.above) is None


class TestRealisedVol:
    def test_constant_returns_zero_vol(self):
        closes = [100 * 1.001 ** i for i in range(40)]
        assert ca.realised_vol(closes) == pytest.approx(0.0, abs=1e-9)

    def test_known_vol(self):
        rng = np.random.default_rng(0)
        rets = rng.normal(0, 0.02, 400)
        closes = list(100 * np.exp(np.cumsum(rets)))
        vol = ca.realised_vol(closes, window=400)
        assert vol == pytest.approx(0.02 * math.sqrt(252), rel=0.1)

    def test_too_short(self):
        assert ca.realised_vol([1, 2, 3]) is None


def _market(ticker, strike, bid, ask, days=7, strike_type="greater", cap=None):
    return {"ticker": ticker, "event_ticker": ticker.rsplit("-", 1)[0], "strike_type": strike_type,
            "floor_strike": strike, "cap_strike": cap, "yes_bid": bid, "yes_ask": ask,
            "close_time": (NOW + timedelta(days=days)).isoformat(), "subtitle": f"> {strike}"}


class TestScoreContracts:
    asset = ca.ASSETS["wti"]

    def test_fair_contract_not_flagged(self):
        p = ca.lognormal_above(60, 60, 0.3, 7 / 365.25)
        df = ca.score_contracts([_market("KXWTI-26DEC16-T60", 60, round(p - 0.01, 2), round(p + 0.01, 2))],
                                self.asset, 60, 0.3, now=NOW)
        assert len(df) == 1 and df.iloc[0]["signal"] == ""

    def test_cheap_contract_flagged_buy_yes_after_fees(self):
        p = ca.lognormal_above(60, 58, 0.3, 7 / 365.25)        # ~0.8
        ask = round(p - 0.10, 2)
        df = ca.score_contracts([_market("KXWTI-26DEC16-T58", 58, ask - 0.02, ask)], self.asset, 60, 0.3, now=NOW)
        row = df.iloc[0]
        assert row["signal"] == "Buy YES"
        assert row["edge_after_fees"] == pytest.approx(p - ask - kalshi_taker_fee(ask))

    def test_rich_contract_flagged_buy_no(self):
        p = ca.lognormal_above(60, 62, 0.3, 7 / 365.25)
        bid = round(p + 0.10, 2)
        df = ca.score_contracts([_market("KXWTI-26DEC16-T62", 62, bid, bid + 0.02)], self.asset, 60, 0.3, now=NOW)
        assert df.iloc[0]["signal"] == "Buy NO"

    def test_small_gap_eaten_by_fees(self):
        """A 2c mispricing inside a 1c spread is still not tradeable after the taker fee."""
        p = ca.lognormal_above(60, 60, 0.3, 7 / 365.25)
        ask = round(p - 0.015, 3)
        df = ca.score_contracts([_market("KXWTI-26DEC16-T60", 60, ask - 0.01, ask)], self.asset, 60, 0.3, now=NOW)
        assert df.iloc[0]["signal"] == ""

    def test_skips_one_sided_expired_and_no_vol(self):
        mkts = [
            _market("KXWTI-26DEC16-T60", 60, None, 0.5),
            _market("KXWTI-26DEC16-T61", 61, 0.5, 0.4),          # crossed
            _market("KXWTI-26DEC01-T60", 60, 0.4, 0.5, days=-1),  # expired
        ]
        assert ca.score_contracts(mkts, self.asset, 60, 0.3, now=NOW).empty
        assert ca.score_contracts([_market("KXWTI-26DEC16-T60", 60, 0.4, 0.5)], self.asset, 60, None, now=NOW).empty

    def test_rate_asset(self):
        fed = ca.ASSETS["fed"]
        df = ca.score_contracts([_market("KXFED-26DEC-T3.75", 3.75, 0.48, 0.52, days=9)], fed, 3.75, None, now=NOW)
        assert df.iloc[0]["model"] == pytest.approx(0.5)

    def test_between_contract(self):
        df = ca.score_contracts([_market("KXWTIW-26DEC12-B60.5", 60, 0.10, 0.14, strike_type="between", cap=61)],
                                self.asset, 60.5, 0.3, now=NOW)
        assert 0 < df.iloc[0]["model"] < 1

    def test_model_curve(self):
        curve = ca.model_curve(self.asset, 60, 0.3, 0.05, 50, 70, n=21)
        assert len(curve) == 21 and curve["p_above"].is_monotonic_decreasing

    def test_years_until(self):
        assert ca.years_until((NOW + timedelta(days=365.25)).isoformat(), NOW) == pytest.approx(1.0)
        assert ca.years_until("2020-01-01T00:00:00Z", NOW) is None
        assert ca.years_until(None, NOW) is None
        assert ca.years_until("garbage", NOW) is None


class TestKalshiParsing:
    def test_orderbook_dollar_strings(self):
        payload = {"orderbook_fp": {"yes_dollars": [["0.40", "100"], ["0.42", "50"]],
                                    "no_dollars": [["0.55", "80"], ["0.50", "200"]]}}
        book = kp.parse_orderbook(payload)
        assert book["bids"] == [(0.42, 50.0), (0.40, 100.0)]          # best first
        assert book["asks"] == [(0.45, 80.0), (0.5, 200.0)]            # 1 - NO bid, best first

    def test_orderbook_integer_cents(self):
        book = kp.parse_orderbook({"orderbook": {"yes": [[40, 10]], "no": [[57, 5]]}})
        assert book["bids"] == [(0.40, 10.0)]
        assert book["asks"] == [(0.43, 5.0)]

    def test_orderbook_empty_and_junk(self):
        assert kp.parse_orderbook({}) == {"bids": [], "asks": []}
        book = kp.parse_orderbook({"orderbook": {"yes": [["x", 1], [0.4], ["0.30", "0"]], "no": None}})
        assert book == {"bids": [], "asks": []}

    def test_market_quote(self):
        q = kp.market_quote({"ticker": "KXWTI-26DEC10-T58.99", "event_ticker": "KXWTI-26DEC10",
                             "strike_type": "greater", "floor_strike": 58.99, "yes_bid_dollars": "0.4100",
                             "yes_ask_dollars": "0.4400", "volume_fp": "1200", "yes_sub_title": "$59 or above"})
        assert q["yes_bid"] == 0.41 and q["yes_ask"] == 0.44
        assert q["floor_strike"] == 58.99 and q["subtitle"] == "$59 or above" and q["volume"] == 1200.0

    def test_market_quote_missing_prices(self):
        q = kp.market_quote({"ticker": "X"})
        assert q["yes_bid"] is None and q["floor_strike"] is None

    def test_get_raises_unavailable(self, monkeypatch):
        import requests

        def boom(*a, **k):
            raise requests.ConnectionError("no route")
        monkeypatch.setattr(kp.requests, "get", boom)
        with pytest.raises(kp.KalshiUnavailable):
            kp._get("/markets")

    def test_get_http_error(self, monkeypatch):
        class Resp:
            status_code = 503
        monkeypatch.setattr(kp.requests, "get", lambda *a, **k: Resp())
        with pytest.raises(kp.KalshiUnavailable, match="503"):
            kp._get("/markets")
