"""Tests for page-level helpers, chart builders, and an end-to-end render of every page.

The end-to-end tests use streamlit.testing.AppTest to run dashboard/app.py with
background services disabled, then switch through all six pages and assert
that none raised.
"""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import pytest

from dashboard import charts, detections
from dashboard.pages import p01_overview, p02_live_arb, p03_findings, p05_canadian, p07_cross_asset


# -- Live arbitrage ---------------------------------------------------------------------

class TestGateTable:
    def test_shape_and_values(self):
        t = p02_live_arb.gate_table({"ce_blocked_numeric": 5480, "ce_passed": 1, "th_blocked_net": 20})
        assert list(t.columns) == ["Gate", "CE", "ME", "TH", "CMP"]
        assert len(t) == len(p02_live_arb.GATES)
        row = t[t["Gate"].str.startswith("Price sum")].iloc[0]
        assert row["CE"] == 5480 and row["ME"] == 0
        assert t[t["Gate"] == "Net edge after taker fees"].iloc[0]["TH"] == 20

    def test_inapplicable_gate_is_blank(self):
        t = p02_live_arb.gate_table({})
        assert pd.isna(t[t["Gate"] == "Net edge after taker fees"].iloc[0]["CE"])

    def test_every_funnel_key_is_a_real_ws_bridge_counter(self):
        """Gate keys must match what ws_bridge publishes, or the table silently shows zeros."""
        import inspect
        import dashboard.ws_bridge as wb
        src = inspect.getsource(wb)
        for _, keys in p02_live_arb.GATES:
            for key in keys.values():
                assert f'"{key}"' in src, key


class TestLegRows:
    def test_ce_prices_dict(self):
        rows = p02_live_arb._leg_rows({"prices": {"A": {"sub": "Bill", "ya": 0.1}, "B": {"ya": 0.55}}})
        assert rows == [("Bill", "10.0¢"), ("B", "55.0¢")]

    def test_threshold_pair(self):
        rows = p02_live_arb._leg_rows({"strategy": "threshold_order", "legs": ["L", "H"],
                                       "yes_ask": 0.41, "no_ask": 0.55})
        assert rows == [("YES L", "41.0¢"), ("NO H", "55.0¢")]

    def test_complement(self):
        assert p02_live_arb._leg_rows({"yes_ask": 0.5, "no_ask": 0.49})[0] == ("YES ask", "50.0¢")

    def test_bare_legs(self):
        assert p02_live_arb._leg_rows({"legs": ["X"]}) == [("X", "—")]


def _frame():
    raw = pd.DataFrame([
        ("2026-11-01T09:16:14Z", "collectively_exhaustive", "KXNEXTSTATE-29", None, 2.5, 6.0, -3.5, 100, "HIGH"),
        ("2026-11-02T06:00:00Z", "threshold_order", "KXW-1-A / KXW-1-B", None, 4.0, 3.0, 1.0, 22, "MED"),
    ], columns=["detected_at", "strategy_type", "ticker", "legs", "gross_edge_cents", "fees_cents",
                "net_edge_cents", "executable_contracts", "confidence"])
    return detections.normalise(raw, "sqlite")


class TestTables:
    def test_overview_recent_table(self):
        t = p01_overview.recent_table(_frame())
        assert list(t["Verdict"]) == ["Executable", "Rejected: fees"]     # newest first
        assert t["Detected"].dt.tz is None

    def test_overview_recent_empty(self):
        assert p01_overview.recent_table(detections.empty_frame()).empty

    def test_live_candidates_table(self):
        t = p02_live_arb.candidates_table(_frame())
        assert set(t["Strategy"]) == {"CE", "TH"}

    def test_cross_asset_signals_table(self):
        from dashboard.cross_asset import ASSETS
        scored = pd.DataFrame([{
            "ticker": "KXWTIW-1-B60", "strike_type": "between", "strike": 60.0, "cap": 61.0, "days": 3.0,
            "bid": 0.1, "ask": 0.14, "model": 0.2, "gap": -0.08, "signal": "Buy YES", "edge_after_fees": 0.05,
        }, {
            "ticker": "KXWTI-1-T62", "strike_type": "greater", "strike": 62.0, "cap": None, "days": 1.0,
            "bid": 0.3, "ask": 0.32, "model": 0.31, "gap": 0.0, "signal": "", "edge_after_fees": -0.01,
        }])
        t = p07_cross_asset.signals_table(scored, ASSETS["wti"])
        assert list(t["Pays if"]) == ["$60.00 – $61.00", "> $62.00"]
        assert list(t["Signal"]) == ["Buy YES", "No edge after fees"]



# -- Charts --------------------------------------------------------------------------------

class TestCharts:
    def test_funnel(self):
        fig = charts.funnel([("a", 6000), ("b", 11), ("c", 0)])
        assert isinstance(fig, go.Figure) and list(fig.data[0].text) == ["6,000", "11", "0"]

    def test_waterfall_colors_net_by_sign(self):
        fig = charts.fee_waterfall(2.5, 6.0)
        assert list(fig.data[0].y) == [2.5, -6.0, -3.5]

    def test_daily_and_scatter(self):
        df = _frame()
        assert len(charts.daily_detections(detections.daily_counts(df)).data) == 2
        sc = charts.gross_vs_net(df)
        assert {t.name for t in sc.data} == {"Rejected: fees exceed edge", "Executable after fees"}

    def test_scatter_merges_duplicates(self):
        df = pd.concat([_frame()] * 5, ignore_index=True)
        fig = charts.gross_vs_net(df)
        assert sum(len(t.x) for t in fig.data) == 2

    def test_depth_and_curve(self):
        assert len(charts.depth_chart([(0.44, 10)], [(0.46, 5)]).data) == 2
        curve = pd.DataFrame({"strike": [1, 2], "p_above": [0.6, 0.4]})
        assert len(charts.probability_curve(curve, pd.DataFrame(), 1.5, "Ref", "$").data) == 1


# -- End to end ---------------------------------------------------------------------------------

@pytest.fixture
def offline(monkeypatch):
    """No Kalshi / Yahoo / Valet calls and no background workers."""
    monkeypatch.setenv("KALSHI_DASHBOARD_NO_SERVICES", "1")
    import dashboard.boc_panel as bp
    import dashboard.cross_asset as ca
    import dashboard.kalshi_public as kp

    def unreachable(*a, **k):
        raise kp.KalshiUnavailable("offline in tests")
    monkeypatch.setattr(kp, "_get", unreachable)
    monkeypatch.setattr(ca, "fetch_reference", lambda asset: {
        "price": 60.0, "as_of": None, "vol": 0.3, "history": None, "source": "test"})
    monkeypatch.setattr(p07_cross_asset, "fetch_reference", ca.fetch_reference)
    monkeypatch.setattr(bp, "fetch_boc_rates_with_db_fallback", lambda: {"policy_rate": 0.0225, "source": "test"})


def _render_page(module: str) -> None:
    import importlib
    importlib.import_module(module).render()


def test_app_shell_renders_overview(offline):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file("../dashboard/app.py", default_timeout=60).run()
    assert not at.exception, at.exception
    assert any("Kalshi arbitrage engine" in m.value for m in at.markdown)
    assert not [e for e in at.error if "hit an error" in str(e.value)]


@pytest.mark.parametrize("module", [
    "dashboard.pages.p01_overview", "dashboard.pages.p02_live_arb", "dashboard.pages.p03_findings",
    "dashboard.pages.p07_cross_asset", "dashboard.pages.p05_canadian",
])
def test_each_page_renders_offline(offline, module):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_function(_render_page, args=(module,), default_timeout=60).run()
    assert not at.exception, at.exception


def test_cross_asset_every_reference(offline):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_function(_render_page, args=("dashboard.pages.p07_cross_asset",), default_timeout=60).run()
    for key in ("usdcad", "eurusd", "usdjpy", "fed"):
        at.button_group(key="p07_asset").set_value(key).run()
        assert not at.exception, (key, at.exception)
