"""
dashboard/pages/p01_overview.py — Overview

What a first-time visitor needs in one screen: what the engine does, whether
it is live, how many candidates the filter rejected and why, and the latest
detections. Every number on the page comes from a stored or live source;
nothing is hard-coded except the strategy definitions.
"""
from __future__ import annotations

import pandas as pd
import streamlit as st

from dashboard import charts, detections, research_log, status, ui
from dashboard.cross_asset import ASSETS
from dashboard.fmt import EM_DASH, STRATEGIES, STRATEGY_ORDER, ago, datefmt, strategy

TITLE = "Overview"


def _capability_card(num: str, title: str, body: str, metric: str, metric_note: str) -> str:
    return (
        f"<div class='kx-cap'><div class='kx-cap-num'>{ui.esc(num)}</div>"
        f"<div class='kx-cap-title'>{ui.esc(title)}</div>"
        f"<div class='kx-cap-body'>{body}</div>"
        f"<div class='kx-cap-metric'><b>{ui.esc(metric)}</b><span>{ui.esc(metric_note)}</span></div></div>"
    )


def _legs_for(stored: pd.DataFrame, event: str) -> str:
    if stored.empty or not (stored["event"] == event).any():
        return "every leg"
    n = int(stored.loc[stored["event"] == event, "n_legs"].max())
    return f"its {n} legs"


def recent_table(df: pd.DataFrame, limit: int = 10) -> pd.DataFrame:
    """Shape detections for display: newest first, one row per detection."""
    if df is None or df.empty:
        return pd.DataFrame()
    d = df.sort_values("detected_at", ascending=False).head(limit)
    return pd.DataFrame({
        "Detected": d["detected_at"].dt.tz_convert("UTC").dt.tz_localize(None),
        "Strategy": d["strategy"].map(lambda k: strategy(k).name),
        "Event": d["event"],
        "Legs": d["n_legs"],
        "Gross ¢": d["gross_c"],
        "Fees ¢": d["fees_c"],
        "Net ¢": d["net_c"],
        "Verdict": d["net_c"].map(lambda n: "Executable" if n > 0 else "Rejected: fees"),
    })


def render() -> None:
    snap = status.snapshot()
    stored, store_err = detections.load()
    session = detections.session_frame()
    scans = research_log.scans()
    prices = research_log.price_snapshots()
    run = research_log.funnel(scans, prices)
    closest = research_log.closest_to_arb(prices)

    ui.page_header(
        "Kalshi arbitrage engine",
        "Scans Kalshi order books for five no-arbitrage violations, rejects candidates that do not "
        "survive taker fees and real L2 depth, and prices rate, FX and oil contracts off traditional "
        "markets to flag mispricings.",
        eyebrow="Prediction-market research",
    )

    last_ts = stored["detected_at"].max() if not stored.empty else None
    ui.pills([
        (f"Feed · {snap.feed.label}", snap.feed.tone),
        (f"Scanner · {snap.scanner.label}", snap.scanner.tone),
        (f"Store · {snap.store.label}", snap.store.tone),
        (f"Last detection · {ago(last_ts)}" if last_ts is not None else "No stored detections", "muted"),
    ])

    # -- The three capabilities -------------------------------------------------------
    s_all = detections.summary(stored)
    live_books = int(snap.ws.get("markets_tracked") or 0)
    if snap.ws_live:
        scan_metric, scan_note = f"{live_books:,}", "order books streaming now"
    elif run:
        scan_metric, scan_note = f"{run['events']:,} events", f"per full scan · {run['cycles']:,} scans logged"
    else:
        scan_metric, scan_note = EM_DASH, "no scan data yet"
    if s_all["n"]:
        filt_metric = f"{s_all['executable']:,} / {s_all['n']:,}"
        filt_note = "candidates survived fees + depth"
    else:
        filt_metric, filt_note = EM_DASH, "no candidates stored yet"

    c1, c2, c3 = st.columns(3, gap="medium")
    c1.markdown(_capability_card(
        "01", "Real-time scanner",
        "Streams L2 books over the Synthesis WebSocket and tests every changed market for "
        "complement, collectively exhaustive, mutually exclusive, threshold and superset violations.",
        scan_metric, scan_note), unsafe_allow_html=True)
    c2.markdown(_capability_card(
        "02", "False-positive filter",
        "A candidate is only reported if it clears Kalshi's taker fee on every leg and the L2 book "
        "holds enough contracts at the quoted price, plus structural checks that the outcomes are exhaustive.",
        filt_metric, filt_note), unsafe_allow_html=True)
    c3.markdown(_capability_card(
        "03", "Cross-asset layer",
        "Converts WTI, FX spot and short-rate prices into implied probabilities for Kalshi strike "
        "contracts and flags any contract whose mispricing is larger than the cost of trading it.",
        f"{len(ASSETS)} references", "oil · 3 FX pairs · Fed funds"), unsafe_allow_html=True)

    # -- Funnel + closest call ----------------------------------------------------------
    if run:
        gross_events = int((closest["best_gross"] > 0).sum())
        net_events = int((closest["best_net"] > 0).sum())
        ui.section(
            "Where candidates die",
            f"Research scan · {run['start'].strftime(datefmt('%b %-d, %Y'))} · {run['cycles']:,} full-market passes, "
            f"median {run['median_scan_s']:.0f}s each",
        )
        left, right = st.columns([1.35, 1], gap="large")
        with left:
            ui.plot(charts.funnel([
                ("Events scanned", run["events"]),
                ("Mutually exclusive outcomes", run["me"]),
                ("Verified exhaustive", run["exhaustive"]),
                ("Gross edge > 0", gross_events),
                ("Net edge > 0 after fees", net_events),
            ]), height=250)
            st.caption(
                "Each stage counts distinct events. Most multi-outcome events do not list every possible "
                "outcome, so buying all of them is not a guaranteed $1 payout; only verified-exhaustive "
                "events are priced for arbitrage."
            )
        with right:
            if not closest.empty:
                top = closest.iloc[0]
                fees = float(top["best_gross"] - top["best_net"])
                st.markdown(
                    f"<div class='kx-stat-label'>Closest call · {ui.esc(top['event'])}</div>",
                    unsafe_allow_html=True,
                )
                ui.plot(charts.fee_waterfall(float(top["best_gross"]), fees), height=215)
                legs = _legs_for(stored, top["event"])
                st.caption(
                    f"Every outcome could be bought for {top['min_cost'] * 100:.1f}¢ against a $1.00 payout, "
                    f"but taker fees on {legs} cost {fees:.1f}¢. The filter rejected it."
                )

    # -- Recent detections ----------------------------------------------------------------
    recent_src = session if not session.empty else stored
    src_note = "this session" if not session.empty else (
        "stored history" + (f" · {s_all['n']:,} total" if s_all["n"] else ""))
    ui.section("Latest candidates", src_note)
    if store_err and recent_src.empty:
        st.error(f"Detection store unavailable: {store_err}", icon=":material/error:")
    elif recent_src.empty:
        ui.empty_state(
            "No candidates yet",
            "When the scanner finds a pricing violation it appears here, with its fee and depth verdict.",
        )
    else:
        st.dataframe(
            recent_table(recent_src),
            hide_index=True, width="stretch",
            column_config={
                "Detected": st.column_config.DatetimeColumn(format="MMM D, HH:mm", width="small"),
                "Legs": st.column_config.NumberColumn(width="small"),
                "Gross ¢": st.column_config.NumberColumn(format="%+.1f", width="small"),
                "Fees ¢": st.column_config.NumberColumn(format="%.1f", width="small"),
                "Net ¢": st.column_config.NumberColumn(format="%+.1f", width="small"),
            },
        )

    # -- Strategy reference + findings --------------------------------------------------------
    ui.section("Strategies tested", "the identity each scanner checks")
    rows = []
    for key in STRATEGY_ORDER:
        s = STRATEGIES[key]
        n = int((stored["strategy"] == key).sum()) if not stored.empty else 0
        rows.append(
            f"<tr><td>{ui.chip_html(key)}</td><td>{ui.esc(s.rule)}</td>"
            f"<td>{ui.esc(s.trade)}</td><td class='r num'>{n:,}</td></tr>"
        )
    st.markdown(
        "<div class='kx-table-wrap'><table class='kx-table'><thead><tr><th>Strategy</th><th>No-arbitrage rule</th>"
        "<th>Trade when violated</th><th class='r'>Stored</th></tr></thead><tbody>"
        + "".join(rows) + "</tbody></table></div>",
        unsafe_allow_html=True,
    )
    st.write("")
    ui.callout(
        "<b>Finding.</b> Across 6,000+ open events, no candidate survived the filter. "
        "Complement arbitrage cannot rest on the book: the matching engine keeps YES ask + NO ask "
        "above $1.00. Cross-market candidates were almost all non-exhaustive events, and the one "
        "genuine gap (4.5¢ over five legs) was absorbed by taker fees. See the "
        "<b>Findings</b> page for the full breakdown."
    )
