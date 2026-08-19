"""
dashboard/app.py
================
Kalshi arbitrage engine: Streamlit entry point.

    streamlit run dashboard/app.py

Responsibilities, in order:
  1. Copy Streamlit secrets into the environment (lower layers read os.environ).
  2. Configure the page and inject the shared CSS.
  3. Start the background services once per server process: Neon warm-up,
     the Synthesis WebSocket feed + arbitrage scanner, and the REST scanner.
  4. Build navigation (st.navigation) and the sidebar status panel.
  5. Run the selected page inside an error boundary.

Layout:
  dashboard/styles.py       design tokens, CSS, Plotly layout
  dashboard/ui.py           shared components (headers, cards, pills, states)
  dashboard/charts.py       Plotly figure builders
  dashboard/status.py       live / stale / offline classification
  dashboard/detections.py   stored + session detections, one query per refresh
  dashboard/pages/pXX_*.py  one module per page, each exposing render()
"""
from __future__ import annotations

import importlib
import logging
import os
import sys
import traceback
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import streamlit as st

from dashboard import status

_log = logging.getLogger(__name__)
_ASSETS = Path(__file__).parent / "assets"

status.bridge_secrets()

st.set_page_config(
    page_title="Kalshi Arbitrage Engine",
    page_icon=str(_ASSETS / "icon.svg"),
    layout="wide",
    initial_sidebar_state="expanded",
    menu_items={
        "Get help": "https://github.com/CyrusBharucha/kalshi-arb",
        "About": "Kalshi arbitrage detection engine by Cyrus Bharucha.",
    },
)

from dashboard.styles import inject_css  # noqa: E402  (after set_page_config)

st.markdown(inject_css(), unsafe_allow_html=True)

# -- Kick off Neon warmup immediately so DB is warm by first query ------------
try:
    from dashboard.data_layer import _warmup_neon_bg as _wnb
    _wnb()
except Exception:
    pass

@st.cache_resource(show_spinner=False)
def _start_services() -> dict:
    """Start background workers once per server process (not per session or rerun)."""
    started = {}
    try:
        from dashboard.data_layer import warm_up
        started["neon_warmup"] = warm_up()
    except Exception:
        _log.warning("Neon warm-up failed to start", exc_info=True)
    try:
        from dashboard.ws_bridge import ensure_ws_running
        ensure_ws_running()
        started["ws"] = True
    except Exception:
        _log.warning("WebSocket feed failed to start", exc_info=True)
    try:
        from dashboard.rest_scanner import start as start_rest
        start_rest()
        started["rest"] = True
    except Exception:
        _log.warning("REST scanner failed to start", exc_info=True)
    return started


# Tests and offline demos set this to render pages without starting network workers.
if os.environ.get("KALSHI_DASHBOARD_NO_SERVICES") != "1":
    _start_services()


# -- Pages ---------------------------------------------------------------------------

def _page(module: str, title: str, icon: str, url: str, default: bool = False) -> st.Page:
    """A page whose module is imported on first visit and whose errors stay contained."""
    def run() -> None:
        try:
            importlib.import_module(module).render()
        except Exception as exc:  # error boundary: one broken panel must not blank the app
            _log.exception("page %s failed", title)
            st.error(f"{title} hit an error: {type(exc).__name__}: {exc}", icon=":material/error:")
            with st.expander("Details"):
                st.code(traceback.format_exc(), language="text")
    run.__name__ = f"page_{url}"
    return st.Page(run, title=title, icon=icon, url_path=url, default=default)


PAGES = [
    _page("dashboard.pages.p01_overview", "Overview", ":material/space_dashboard:", "overview", default=True),
    _page("dashboard.pages.p02_live_arb", "Live Arbitrage", ":material/bolt:", "live"),
    _page("dashboard.pages.p03_findings", "Findings", ":material/lab_research:", "findings"),
    _page("dashboard.pages.p07_cross_asset", "Cross-Asset", ":material/currency_exchange:", "cross-asset"),
    _page("dashboard.pages.p05_canadian", "Canadian Markets", ":material/flag:", "canadian"),
]

st.logo(str(_ASSETS / "logo.svg"), icon_image=str(_ASSETS / "icon.svg"), size="large")
nav = st.navigation(PAGES, position="sidebar")


# -- Sidebar --------------------------------------------------------------------------

def _side_row(label: str, light: status.Light) -> str:
    color = {"good": "#22C55E", "warn": "#FBB315", "bad": "#EF4444"}.get(light.tone, "#6B7685")
    title = f" title='{light.detail}'" if light.detail else ""
    return (f"<div class='kx-side-row'{title}><span>{label}</span>"
            f"<b style='color:{color}'><i style='background:{color}'></i>{light.label}</b></div>")


with st.sidebar:
    @st.fragment(run_every="10s")
    def _sidebar_status() -> None:
        snap = status.snapshot()
        st.markdown(
            "<div class='kx-side-label'>System</div>"
            + _side_row("L2 feed", snap.feed)
            + _side_row("Scanner", snap.scanner)
            + _side_row("Store", snap.store),
            unsafe_allow_html=True,
        )

    _sidebar_status()
    st.toggle(
        "Live updates", value=True, key="live_updates",
        help="Refresh live panels every few seconds. Turn off to freeze the view while reading.",
    )
    st.markdown(
        "<div class='kx-side-foot'>Built by <a href='https://www.linkedin.com/in/cyrus-bharucha' "
        "target='_blank'>Cyrus Bharucha</a> · <a href='https://github.com/CyrusBharucha/kalshi-arb' "
        "target='_blank'>Source</a><br>Research tool. Detects, never trades.</div>",
        unsafe_allow_html=True,
    )


# -- Global banners -------------------------------------------------------------------

_feed_error = status.latest_feed_error()
if _feed_error:
    st.error(_feed_error, icon=":material/key_off:")

nav.run()
