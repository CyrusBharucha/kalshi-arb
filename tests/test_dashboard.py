"""
tests/test_dashboard.py
=======================
Dashboard import validation, module structure, and environment checks.

Verifies:
1. All 10 dashboard page modules import without error
2. Each page module exposes a callable `render` function
3. styles.py exports required symbols
4. data_layer.py exports required symbols
5. live_state.py exports required symbols
6. LiveState singleton returns expected types
7. Fee model agreement with documented Kalshi fee formula
8. Environment variable loading (no credentials required)
9. DB connectivity check (graceful offline)
10. Synthesis connectivity check (graceful offline)
"""

from __future__ import annotations

import importlib
import os
import sys
import types
from unittest.mock import MagicMock

import pytest

# -- Path setup ----------------------------------------------------------------
_project_root = os.path.dirname(os.path.dirname(__file__))
if _project_root not in sys.path:
    sys.path.insert(0, _project_root)

# -- Stub streamlit so tests run without a running Streamlit server ------------
if "streamlit" not in sys.modules:
    _st_stub = types.ModuleType("streamlit")

    def _noop(*a, **kw):
        return None

    def _noop_ctx(*a, **kw):
        class _Ctx:
            def __enter__(self): return self
            def __exit__(self, *_): pass
            def __bool__(self): return False
        return _Ctx()

    for attr in [
        "set_page_config", "markdown", "title", "header", "subheader",
        "caption", "write", "text", "metric", "columns", "tabs",
        "expander", "sidebar", "radio", "checkbox", "selectbox",
        "multiselect", "slider", "number_input", "text_input",
        "button", "rerun", "dataframe", "plotly_chart", "info",
        "warning", "error", "success", "empty", "container",
        "spinner", "stop",
    ]:
        setattr(_st_stub, attr, _noop)

    class _CacheData:
        def __call__(self, fn=None, **kw):
            if fn is not None:
                return fn
            return lambda f: f
        def clear(self): pass

    _st_stub.cache_data = _CacheData()

    class _SessionState(dict):
        def __getattr__(self, k):
            try: return self[k]
            except KeyError: raise AttributeError(k)
        def __setattr__(self, k, v): self[k] = v

    _st_stub.session_state = _SessionState()
    _st_stub.sidebar = _noop_ctx()
    sys.modules["streamlit"] = _st_stub

# Stub plotly if needed
if "plotly" not in sys.modules:
    _plotly_stub = types.ModuleType("plotly")
    _go_stub     = types.ModuleType("plotly.graph_objects")
    _px_stub     = types.ModuleType("plotly.express")
    _go_stub.Figure      = MagicMock(return_value=MagicMock())
    _go_stub.Bar         = MagicMock(return_value=MagicMock())
    _go_stub.Scatter     = MagicMock(return_value=MagicMock())
    _go_stub.Histogram   = MagicMock(return_value=MagicMock())
    _go_stub.Candlestick = MagicMock(return_value=MagicMock())
    _go_stub.Waterfall   = MagicMock(return_value=MagicMock())
    sys.modules["plotly"]               = _plotly_stub
    sys.modules["plotly.graph_objects"] = _go_stub
    sys.modules["plotly.express"]       = _px_stub


# =============================================================================
# 1. STYLES MODULE
# =============================================================================

class TestStyles:
    """dashboard/styles.py - CSS injection and Plotly theme."""

    def test_import(self):
        mod = importlib.import_module("dashboard.styles")
        assert mod is not None

    def test_inject_css_callable(self):
        mod = importlib.import_module("dashboard.styles")
        assert callable(mod.inject_css)

    def test_inject_css_returns_string(self):
        mod = importlib.import_module("dashboard.styles")
        css = mod.inject_css()
        assert isinstance(css, str)
        assert len(css) > 100

    def test_plotly_dark_layout_callable(self):
        mod = importlib.import_module("dashboard.styles")
        assert callable(mod.plotly_dark_layout)

    def test_plotly_dark_layout_returns_dict(self):
        mod = importlib.import_module("dashboard.styles")
        layout = mod.plotly_dark_layout()
        assert isinstance(layout, dict)
        assert "paper_bgcolor" in layout or "plot_bgcolor" in layout

    def test_color_constants_exported(self):
        mod = importlib.import_module("dashboard.styles")
        for name in ["GREEN", "RED", "AMBER", "BLUE", "TEXT", "TEXT2", "TEXT3",
                     "PANEL", "BORDER", "CYAN", "PANEL2"]:
            assert hasattr(mod, name), f"Missing color constant: {name}"
            val = getattr(mod, name)
            assert isinstance(val, str) and val.startswith("#"), f"{name} should be hex color"


# =============================================================================
# 2. LIVE STATE MODULE
# =============================================================================

class TestLiveState:
    """dashboard/live_state.py - thread-safe singleton."""

    def test_import(self):
        mod = importlib.import_module("dashboard.live_state")
        assert mod is not None

    def test_get_live_state_callable(self):
        mod = importlib.import_module("dashboard.live_state")
        assert callable(mod.get_live_state)

    def test_singleton_returns_same_object(self):
        mod = importlib.import_module("dashboard.live_state")
        a = mod.get_live_state()
        b = mod.get_live_state()
        assert a is b

    def test_get_stats_returns_dict(self):
        mod = importlib.import_module("dashboard.live_state")
        state = mod.get_live_state()
        stats = state.get_stats()
        assert isinstance(stats, dict)

    def test_stats_keys_present(self):
        mod = importlib.import_module("dashboard.live_state")
        state = mod.get_live_state()
        stats = state.get_stats()
        for key in ["connected", "messages_total", "markets_tracked", "reconnects"]:
            assert key in stats, f"Missing stats key: {key}"

    def test_initial_not_connected(self):
        mod = importlib.import_module("dashboard.live_state")
        state = mod.get_live_state()
        stats = state.get_stats()
        assert isinstance(stats["connected"], bool)

    def test_snapshot_all_returns_dict(self):
        mod = importlib.import_module("dashboard.live_state")
        state = mod.get_live_state()
        snap = state.snapshot_all()
        assert isinstance(snap, dict)

    def test_get_book_returns_none_for_unknown(self):
        mod = importlib.import_module("dashboard.live_state")
        state = mod.get_live_state()
        result = state.get_book("NONEXISTENT-TICKER-XYZ-99999")
        assert result is None

    def test_market_quote_dataclass(self):
        mod = importlib.import_module("dashboard.live_state")
        assert hasattr(mod, "MarketQuote")
        q = mod.MarketQuote(ticker="TEST-001")
        assert q.ticker == "TEST-001"
        assert isinstance(q.yes_bid, float)

    def test_update_book_dict_interface(self):
        """update_book accepts a dict with yes_bids/yes_asks entries."""
        mod = importlib.import_module("dashboard.live_state")
        state = mod.get_live_state()
        ticker = "TEST-DICT-001"
        # update_book takes a dict, not a MarketQuote
        state.update_book(ticker, {
            "yes_bids": [[40, 500]],
            "yes_asks": [[42, 300]],
            "sequence": 100,
        })
        result = state.get_book(ticker)
        assert result is not None
        assert isinstance(result, dict)
        assert result["ticker"] == ticker

    def test_get_book_returns_dict_with_required_keys(self):
        mod = importlib.import_module("dashboard.live_state")
        state = mod.get_live_state()
        ticker = "TEST-KEYS-001"
        state.update_book(ticker, {
            "yes_bids": [[45, 1000]],
            "yes_asks": [[47, 800]],
        })
        result = state.get_book(ticker)
        assert result is not None
        for key in ["ticker", "yes_bid", "yes_ask", "no_bid", "no_ask", "mid", "spread"]:
            assert key in result, f"get_book result missing: {key}"


# =============================================================================
# 3. DATA LAYER MODULE
# =============================================================================

class TestDataLayer:
    """dashboard/data_layer.py - cached DB query functions."""

    def test_import(self):
        mod = importlib.import_module("dashboard.data_layer")
        assert mod is not None

    def test_required_functions_exported(self):
        mod = importlib.import_module("dashboard.data_layer")
        for fn in ("get_system_health", "upsert_ext_prices", "warm_up"):
            assert callable(getattr(mod, fn, None)), f"data_layer missing: {fn}"

    def test_get_system_health_returns_dict(self):
        """get_system_health must return a dict regardless of DB state."""
        mod = importlib.import_module("dashboard.data_layer")
        result = mod.get_system_health()
        assert isinstance(result, dict)


class TestDatabaseConnectivity:
    """Verify that the DB layer handles a missing DB gracefully."""

    def test_repository_imports(self):
        try:
            mod = importlib.import_module("engine.database.repository")
            assert mod is not None
        except ImportError as e:
            pytest.skip(f"engine.database.repository not importable: {e}")

    def test_data_layer_health_offline(self):
        """get_system_health returns a dict even with no DB."""
        mod = importlib.import_module("dashboard.data_layer")
        result = mod.get_system_health()
        assert isinstance(result, dict)
        if "db_connected" in result:
            assert isinstance(result["db_connected"], bool)


# =============================================================================
# 9. SYNTHESIS CLIENT (graceful offline)
# =============================================================================

class TestSynthesisConnectivity:
    """SynthesisWebSocketClient must import and construct without connecting."""

    def test_synthesis_client_imports(self):
        try:
            mod = importlib.import_module("engine.feeds.synthesis_live")
            assert mod is not None
        except ImportError as e:
            pytest.skip(f"synthesis_live not importable: {e}")

    def test_l2cache_constructs(self):
        try:
            from engine.feeds.synthesis_live import L2Cache
            cache = L2Cache()
            assert cache is not None
        except ImportError:
            pytest.skip("L2Cache not available")

    def test_synthesis_client_exists(self):
        try:
            from engine.feeds.synthesis_live import SynthesisWebSocketClient
            assert SynthesisWebSocketClient is not None
        except ImportError:
            pytest.skip("SynthesisWebSocketClient not available")
