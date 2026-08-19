"""
dashboard/pages/p05_canadian.py — Canadian Markets

Bank of Canada rate data, meeting schedule, USD/CAD live pricing, and
rate differential context for CAD-denominated Kalshi contracts.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import streamlit as st

from dashboard import boc_panel, charts, ui
from dashboard.fmt import EM_DASH, ago, datefmt

_log = logging.getLogger(__name__)

TITLE = "Canadian Markets"


@st.cache_data(ttl=600, show_spinner=False)
def _usdcad_data() -> Optional[Dict[str, Any]]:
    try:
        import yfinance as yf
        import pandas as pd
        from dashboard.cross_asset import realised_vol
        hist = yf.Ticker("USDCAD=X").history(period="6mo", interval="1d", auto_adjust=False)
        if hist is None or hist.empty:
            return None
        closes = hist["Close"].dropna()
        return {
            "rate": float(closes.iloc[-1]),
            "prev": float(closes.iloc[-2]) if len(closes) > 1 else None,
            "high_6m": float(closes.max()),
            "low_6m": float(closes.min()),
            "vol": realised_vol(closes.tolist()),
            "history": closes.reset_index().rename(
                columns={closes.index.name or "index": "date", "Close": "close"}
            ),
        }
    except Exception as exc:
        _log.warning("USD/CAD fetch failed: %s", exc)
        return None


@st.cache_data(ttl=600, show_spinner=False)
def _fed_rate() -> Optional[float]:
    try:
        import yfinance as yf
        hist = yf.Ticker("^IRX").history(period="5d", interval="1d", auto_adjust=False)
        if hist is None or hist.empty:
            return None
        return float(hist["Close"].dropna().iloc[-1])
    except Exception:
        return None


def render() -> None:
    ui.page_header(
        "Canadian markets",
        "Live USD/CAD, Bank of Canada rates, rate differential, and meeting schedule "
        "for CAD contracts on Kalshi.",
        eyebrow="Research",
    )

    # -- Next meeting highlight -------------------------------------------------------
    nxt = boc_panel.next_boc_meeting()
    rates = boc_panel.fetch_boc_rates_with_db_fallback()
    cad = _usdcad_data()
    fed = _fed_rate()

    # -- Top metrics ------------------------------------------------------------------
    metrics = []
    if nxt:
        day, days = nxt
        when = "Today" if days == 0 else ("Tomorrow" if days == 1 else f"In {days} days")
        metrics.append(("Next BOC announcement", day.strftime(datefmt("%b %-d, %Y")), f"{when} · 9:45 ET"))
    else:
        metrics.append(("Next BOC announcement", EM_DASH, "schedule not yet published"))

    if cad:
        chg = ((cad["rate"] / cad["prev"]) - 1) * 100 if cad["prev"] else 0
        metrics.append(("USD/CAD", f"{cad['rate']:.4f}", f"{chg:+.2f}% today"))

    boc_pct = float(rates["policy_rate"]) * 100 if rates and rates.get("policy_rate") is not None else None
    if boc_pct is not None and fed is not None:
        diff_bp = round((boc_pct - fed) * 100)
        metrics.append(("BOC − Fed spread", f"{diff_bp:+d} bp",
                        f"BOC {boc_pct:.2f}% · Fed ~{fed:.2f}%"))
    elif boc_pct is not None:
        metrics.append(("BOC policy rate", f"{boc_pct:.2f}%", "overnight target"))

    ui.stat_row(metrics)

    # -- USD/CAD chart ----------------------------------------------------------------
    if cad and cad.get("history") is not None and not cad["history"].empty:
        ui.section("USD/CAD — 6 months", f"range {cad['low_6m']:.4f} – {cad['high_6m']:.4f} · "
                   f"vol {cad['vol'] * 100:.1f}%")
        ui.plot(charts.line(cad["history"], "date", "close", "USD/CAD", y_title="USD/CAD"), height=280)

    # -- Live BOC rates ---------------------------------------------------------------
    ui.section("Bank of Canada rates", "Valet API")
    if boc_panel.has_any_rate(rates):
        ui.kv_table(boc_panel.build_boc_rows(rates))
        st.caption(f"Source: {rates.get('source', 'Bank of Canada Valet')}")
    else:
        ui.empty_state("Bank of Canada data unavailable",
                       "The Valet API did not answer and no cached rates are stored.")

    # -- Meeting schedule -------------------------------------------------------------
    ui.section("Rate announcement schedule", "Bank of Canada published dates")
    today = datetime.now(timezone.utc).date()
    future = [d for d in boc_panel.BOC_MEETING_DATES if d >= today]
    if future:
        cols = st.columns(min(len(future), 4), gap="medium")
        for i, d in enumerate(future[:8]):
            days_away = (d - today).days
            if days_away == 0:
                label = "Today"
            elif days_away <= 30:
                label = f"In {days_away} days"
            else:
                label = d.strftime(datefmt("%b %-d, %Y"))
            with cols[i % min(len(future), 4)]:
                st.markdown(
                    f"<div class='kx-cap' style='padding:1rem'>"
                    f"<div class='kx-cap-title'>{d.strftime(datefmt('%B %-d, %Y'))}</div>"
                    f"<div class='kx-cap-body'>{label}</div>"
                    f"</div>",
                    unsafe_allow_html=True,
                )

    # -- Context ----------------------------------------------------------------------
    st.write("")
    ui.callout(
        "**Why this page matters for Kalshi.** USD/CAD contracts are priced off spot FX "
        "in the cross-asset model. The BOC–Fed rate spread drives the currency pair: when "
        "the spread widens (BOC cuts faster than the Fed), CAD weakens. The 6-month chart "
        "above shows the regime the cross-asset model is pricing into. BOC decision contracts, "
        "when Kalshi lists them, fit the same rate model with CORRA as the centre."
    )
