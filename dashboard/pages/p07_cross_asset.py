"""
dashboard/pages/p07_cross_asset.py — Cross-asset

Prices Kalshi strike contracts off traditional markets. For a chosen reference
(WTI futures, an FX pair or the short rate) the page pulls the open Kalshi
contracts in the matching series, computes each contract's model probability,
and flags contracts whose price is wrong by more than the bid/ask spread plus
taker fees. Models live in dashboard/cross_asset.py.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

import pandas as pd
import streamlit as st

from dashboard import boc_panel, charts, kalshi_public, ui
from dashboard.cross_asset import ASSETS, Asset, fetch_reference, model_curve, score_contracts, years_until
from dashboard.fmt import EM_DASH, ago, pct, plural

_log = logging.getLogger(__name__)

TITLE = "Cross-asset"
FED_BASIS_DEFAULT = 0.25  # 3-month T-bill yield -> expected Fed upper bound, % points


@st.cache_data(ttl=600, show_spinner=False, max_entries=16)
def _reference(asset_key: str) -> Dict[str, Any]:
    return fetch_reference(ASSETS[asset_key])


@st.cache_data(ttl=120, show_spinner=False, max_entries=16)
def _contracts(asset_key: str) -> list:
    out = []
    for series in ASSETS[asset_key].series:
        out.extend(kalshi_public.series_markets(series))
    return out


def _fmt_level(asset: Asset, v: Optional[float]) -> str:
    if v is None:
        return EM_DASH
    if asset.unit == "$":
        return f"${v:,.{asset.decimals}f}"
    if asset.unit == "%":
        return f"{v:.{asset.decimals}f}%"
    return f"{v:,.{asset.decimals}f}"


def signals_table(scored: pd.DataFrame, asset: Asset) -> pd.DataFrame:
    def strike_label(r) -> str:
        if r["strike_type"] == "between" and pd.notna(r["cap"]):
            return f"{_fmt_level(asset, r['strike'])} – {_fmt_level(asset, r['cap'])}"
        sym = {"greater": ">", "greater_or_equal": "≥", "less": "<", "less_or_equal": "≤"}.get(r["strike_type"], "")
        return f"{sym} {_fmt_level(asset, r['strike'])}"

    return pd.DataFrame({
        "Contract": scored["ticker"],
        "Pays if": scored.apply(strike_label, axis=1),
        "Days": scored["days"],
        "Bid": scored["bid"] * 100,
        "Ask": scored["ask"] * 100,
        "Model": scored["model"] * 100,
        # round then add 0.0 so values like -0.004 do not print as "-0.0"
        "Mid − model": (scored["gap"] * 100).round(1) + 0.0,
        "Signal": scored["signal"].replace("", "No edge after fees"),
        "Edge after fees ¢": (scored["edge_after_fees"] * 100).round(1) + 0.0,
    })


def _reference_panel(asset: Asset) -> Optional[Dict[str, Any]]:
    """Reference price + volatility, with a manual fallback when Yahoo is unreachable."""
    try:
        with st.spinner(f"Fetching {asset.yahoo}…"):
            return _reference(asset.key)
    except Exception as exc:
        _log.warning("reference fetch failed for %s: %s", asset.yahoo, exc)
        st.warning(f"Live {asset.label} price unavailable ({type(exc).__name__}). "
                   "Enter a reference level to run the model by hand.", icon=":material/cloud_off:")
        level = st.number_input(f"{asset.label} reference level", value=None, placeholder="type a level",
                                format=f"%.{asset.decimals}f", key=f"p07_manual_{asset.key}")
        if level is None:
            return None
        return {"price": float(level), "as_of": None, "vol": None, "history": None, "source": "manual input"}


def _boc_section() -> None:
    ui.section("Bank of Canada", "reference rates for CAD rate contracts")
    rates = boc_panel.fetch_boc_rates_with_db_fallback()
    nxt = boc_panel.next_boc_meeting()
    left, right = st.columns([1.4, 1], gap="large")
    with left:
        if boc_panel.has_any_rate(rates):
            ui.kv_table(boc_panel.build_boc_rows(rates))
            st.caption(f"Source: {rates.get('source', 'Bank of Canada Valet')}")
        else:
            ui.empty_state("Bank of Canada data unavailable",
                           "The Valet API did not answer and no cached rates are stored.")
    with right:
        if nxt:
            day, days = nxt
            when = "today" if days == 0 else ("tomorrow" if days == 1 else f"in {days} days")
            from dashboard.fmt import datefmt
            ui.stat_row([("Next rate announcement", day.strftime(datefmt("%b %-d, %Y")), f"{when} · 9:45 ET")])
        st.caption("Context for CAD contracts. USD/CAD contracts are priced off spot FX; Bank of Canada "
                   "decision contracts, when Kalshi lists them, fit the same rate model with CORRA as the centre.")


def render() -> None:
    ui.page_header(
        "Cross-asset",
        "Converts oil, FX and short-rate prices into implied probabilities for Kalshi strike contracts, then "
        "flags contracts whose price is off by more than the spread plus taker fees.",
        eyebrow="Research",
    )

    key = st.segmented_control(
        "Reference market", list(ASSETS), default="wti", format_func=lambda k: ASSETS[k].label,
        key="p07_asset",
    ) or "wti"
    asset = ASSETS[key]

    ref = _reference_panel(asset)
    if ref is None:
        _boc_section()
        return

    # -- Model inputs ----------------------------------------------------------------------
    with st.expander("Model inputs", icon=":material/tune:"):
        if asset.model == "rate":
            basis = st.number_input(
                "T-bill → policy-rate basis (% points)", value=FED_BASIS_DEFAULT, step=0.05, format="%.2f",
                help="The 3-month bill trades below the Fed's upper bound; this shifts it to an expected upper bound.",
            )
            reference = ref["price"] + basis
            vol = None
            st.caption("Rate model: the post-meeting upper bound is normal around the expected rate, "
                       "σ = 25 bp × √(meetings to expiry).")
        else:
            default_vol = float(ref["vol"] or 0.30)
            vol = st.slider("Annualised volatility", 0.02, 1.0, round(default_vol, 3), 0.005, format="%.3f",
                            help="Defaults to 30-day realised volatility of daily closes.")
            reference = ref["price"]
            st.caption("Lognormal model, zero drift: P(S_T > K) = N(d₂), d₂ = [ln(S/K) − σ²T/2] / σ√T.")

    ref_label = "Expected upper bound" if asset.model == "rate" else "Reference"

    # -- Price history sparkline -----------------------------------------------------------
    history = ref.get("history")
    if history is not None and not history.empty:
        h = history.copy()
        pct_change = ((h["close"].iloc[-1] / h["close"].iloc[0]) - 1) * 100
        hi = h["close"].max()
        lo = h["close"].min()
        rng = ((hi / lo) - 1) * 100 if lo else 0
        ui.stat_row([
            (asset.label, _fmt_level(asset, ref["price"]) if asset.model != "rate" else f"{ref['price']:.2f}%",
             ref["source"] + (f" · {ago(ref['as_of'])}" if ref.get("as_of") is not None else "")),
            ("3-month change", f"{pct_change:+.1f}%", f"range {_fmt_level(asset, lo)} – {_fmt_level(asset, hi)}"),
            ("Volatility" if asset.model != "rate" else "Rate σ per meeting",
             pct(vol) if vol else ("25 bp" if asset.model == "rate" else EM_DASH),
             "30-day realised" if (vol and ref.get("vol") and abs(vol - ref["vol"]) < 1e-9) else
             ("user input" if vol else "fixed step")),
        ])
        suffix = "%" if asset.unit == "%" else ""
        ui.section("Price history", f"3-month daily closes · {asset.yahoo}")
        ui.plot(charts.line(h, "date", "close", asset.label, suffix=suffix, y_title=asset.label), height=260)
    else:
        ui.stat_row([
            (asset.label, _fmt_level(asset, ref["price"]) if asset.model != "rate" else f"{ref['price']:.2f}%",
             ref["source"] + (f" · {ago(ref['as_of'])}" if ref.get("as_of") is not None else "")),
            (ref_label, _fmt_level(asset, reference), "T-bill + basis, model centre")
            if asset.model == "rate" else
            ("1-day move (1σ)", f"±{_fmt_level(asset, reference * (vol or 0) / 252 ** 0.5)}",
             "implied by the volatility input"),
            ("Volatility" if asset.model != "rate" else "Rate σ per meeting",
             pct(vol) if vol else ("25 bp" if asset.model == "rate" else EM_DASH),
             "30-day realised" if (vol and ref.get("vol") and abs(vol - ref["vol"]) < 1e-9) else
             ("user input" if vol else "fixed step")),
        ])

    # -- Kalshi contracts ------------------------------------------------------------------
    try:
        with st.spinner("Loading Kalshi contracts…"):
            markets = _contracts(key)
    except kalshi_public.KalshiUnavailable as exc:
        st.warning(f"Kalshi contracts unavailable: {exc}. The model curve is shown without market prices.",
                   icon=":material/cloud_off:")
        markets = []

    scored = score_contracts(markets, asset, reference, vol)
    if scored.empty:
        horizon = 30 / 365.25
        lo, hi = (reference - 1.0, reference + 1.0) if asset.model == "rate" else (reference * 0.85, reference * 1.15)
        ui.section("Implied probability curve", "30-day horizon")
        ui.plot(charts.probability_curve(model_curve(asset, reference, vol, horizon, lo, hi), pd.DataFrame(),
                                         reference, ref_label, asset.unit), height=340)
        ui.empty_state(
            "No priced Kalshi contracts",
            f"No open two-sided contracts found in {', '.join(asset.series)}. The curve shows what the model "
            "would pay for any strike.",
        )
        _boc_section()
        return

    flagged = scored[scored["signal"] != ""]
    ui.stat_row([
        ("Contracts priced", f"{len(scored):,}", plural(scored["event"].nunique(), "expiry", "expiries")),
        ("Flagged after fees", f"{len(flagged):,}", "edge > spread + fees", "pos" if len(flagged) else "dim"),
        ("Largest mid − model gap", f"{scored['gap'].abs().max() * 100:.1f} pp", "before costs"),
    ])

    events = scored.groupby("event")["days"].min().sort_values()
    ev = st.selectbox(
        "Expiry", events.index.tolist(),
        format_func=lambda e: f"{e} · {events[e]:.1f} days", key=f"p07_ev_{key}",
    )
    sub = scored[scored["event"] == ev]
    above = sub[sub["strike_type"].isin(["greater", "greater_or_equal"])]
    t_years = years_until(sub["close_time"].iloc[0]) or 1 / 365.25
    strikes = sub["strike"].dropna()
    span = (strikes.max() - strikes.min()) or (0.5 if asset.model == "rate" else reference * 0.05)
    lo, hi = min(strikes.min(), reference) - span * 0.25, max(strikes.max(), reference) + span * 0.25

    ui.section("Implied probability curve", f"{ev} · model P(above strike) vs Kalshi YES prices")
    ui.plot(charts.probability_curve(model_curve(asset, reference, vol, t_years, lo, hi), above,
                                     reference, ref_label, asset.unit), height=360, key=f"curve_{ev}")
    if above.empty:
        st.caption("This expiry lists range contracts only; their model and market prices are in the table below.")

    ui.section("Contracts", plural(len(sub), "contract"))
    st.dataframe(
        signals_table(sub, asset), hide_index=True, width="stretch",
        column_config={
            "Days": st.column_config.NumberColumn(format="%.1f", width="small"),
            "Bid": st.column_config.NumberColumn("Bid ¢", format="%.0f", width="small"),
            "Ask": st.column_config.NumberColumn("Ask ¢", format="%.0f", width="small"),
            "Model": st.column_config.ProgressColumn("Model %", format="%.1f", min_value=0, max_value=100),
            "Mid − model": st.column_config.NumberColumn("Mid − model (pp)", format="%+.1f"),
            "Edge after fees ¢": st.column_config.NumberColumn(format="%+.1f"),
        },
    )
    st.caption("A contract is flagged only when the model value beats the ask (Buy YES) or the bid beats it "
               "(Buy NO) by more than the taker fee. Relative value, not a riskless arbitrage: the model "
               "can be wrong.")

    with st.expander("Methodology and limits", icon=":material/menu_book:"):
        st.markdown(
            "- **FX and oil** use a driftless lognormal terminal distribution, i.e. a Black-Scholes digital "
            "with r = 0. Volatility defaults to 30-day realised; implied vol from options would be better.\n"
            "- **Fed funds** uses the 3-month T-bill plus a basis as the expected upper bound, normal with "
            "25 bp of uncertainty per meeting. Fed funds futures would give a sharper centre.\n"
            "- Range contracts (\"between\") are priced as P(above floor) − P(above cap).\n"
            "- Kalshi WTI contracts settle on the front-month future, which is what CL=F tracks; FX contracts "
            "settle on a fixing that can differ slightly from Yahoo's spot.\n"
            "- Code: `dashboard/cross_asset.py`, `analysis/probability_engine.py`."
        )

    _boc_section()
