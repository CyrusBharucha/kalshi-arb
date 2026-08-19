"""
dashboard/pages/p02_live_arb.py — Live arbitrage

The scanner's view of the market right now: what is being scanned, which
candidates were found this session, and where the false-positive filter
rejected the rest. Live panels refresh in a fragment every 5 seconds (when
"Live updates" is on) so the rest of the page does not rerun.
"""
from __future__ import annotations

import time
from typing import Any, Dict, List

import pandas as pd
import streamlit as st

from dashboard import charts, detections, status, ui
from dashboard.fmt import (
    EM_DASH, STRATEGIES, STRATEGY_ORDER, ago, cents, dollars_to_cents, duration, integer, plural, strategy,
)

TITLE = "Live arbitrage"
REFRESH_S = 5

# Gate counters published by ws_bridge every 60 scanner cycles (LiveState.get_scanner_funnel).
# (label, {strategy code: funnel key}). Order follows the scanner: cheap local checks first.
GATES: List[tuple] = [
    ("Price sum / edge before fees", {"CE": "ce_blocked_numeric", "ME": "me_blocked_numeric",
                                      "TH": "th_blocked_monotonicity"}),
    ("Price floor (stale 1-5¢ quotes)", {"TH": "th_blocked_floor", "CMP": "blocked_floor"}),
    ("Minimum-tick illiquid legs", {"CE": "ce_blocked_min_tick", "ME": "me_blocked_min_tick",
                                    "CMP": "blocked_min_tick"}),
    ("Gross edge > 10¢ (crossed / stale)", {"TH": "th_blocked_gross"}),
    ("Net edge after taker fees", {"TH": "th_blocked_net"}),
    ("Outcomes not provably exhaustive", {"CE": "ce_blocked_structural"}),
    ("Event not in Synthesis groups", {"CE": "ce_blocked_synthesis", "ME": "me_blocked_synthesis"}),
    ("Missing quotes on some legs", {"CE": "ce_blocked_full_leg", "ME": "me_blocked_full_leg"}),
    ("Insufficient L2 depth", {"CE": "ce_blocked_depth", "ME": "me_blocked_depth",
                               "TH": "th_blocked_depth"}),
    ("Duplicate within TTL", {"CE": "ce_blocked_ttl", "ME": "me_blocked_ttl", "TH": "th_blocked_ttl",
                              "CMP": "blocked_ttl"}),
    ("Passed every gate", {"CE": "ce_passed", "ME": "me_passed", "TH": "th_passed",
                           "CMP": "passed_book"}),
]
GATE_COLUMNS = ["CE", "ME", "TH", "CMP"]


def gate_table(funnel: Dict[str, Any]) -> pd.DataFrame:
    """Rows = gates, columns = strategies, values = candidates stopped at that gate."""
    rows = []
    for label, keys in GATES:
        row: Dict[str, Any] = {"Gate": label}
        for col in GATE_COLUMNS:
            key = keys.get(col)
            row[col] = int(funnel.get(key) or 0) if key else None
        rows.append(row)
    return pd.DataFrame(rows, columns=["Gate"] + GATE_COLUMNS)


def candidates_table(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame()
    return pd.DataFrame({
        "Seen": df["detected_at"].dt.tz_localize(None),
        "Strategy": df["strategy"].map(lambda k: strategy(k).code),
        "Market / event": df["ticker"],
        "Legs": df["n_legs"],
        "Gross ¢": df["gross_c"],
        "Fees ¢": df["fees_c"],
        "Net ¢": df["net_c"],
        "Size": df["contracts"],
        "Depth": df["confidence"].replace("", EM_DASH),
        "Source": df["source"].map({"session": "live"}).fillna(df["source"]),
    })


def _leg_rows(opp: Dict[str, Any]) -> List[tuple]:
    """(leg, price) pairs from whatever shape the scanner emitted."""
    prices = opp.get("prices")
    if isinstance(prices, dict) and prices:
        out = []
        for tk, v in prices.items():
            if isinstance(v, dict):
                label = v.get("sub") or tk
                p = v.get("ya", v.get("yes_ask", v.get("price")))
            else:
                label, p = tk, v
            out.append((str(label), dollars_to_cents(p)))
        return out
    legs = opp.get("legs") or opp.get("tickers") or []
    if opp.get("strategy") == "threshold_order" and len(legs) == 2:
        return [(f"YES {legs[0]}", dollars_to_cents(opp.get("yes_ask"))),
                (f"NO {legs[1]}", dollars_to_cents(opp.get("no_ask")))]
    if opp.get("yes_ask") is not None and opp.get("no_ask") is not None:
        return [("YES ask", dollars_to_cents(opp.get("yes_ask"))),
                ("NO ask", dollars_to_cents(opp.get("no_ask")))]
    return [(str(l), EM_DASH) for l in legs]


def _detail(opp: Dict[str, Any], row: pd.Series) -> None:
    s = strategy(row["strategy"])
    left, right = st.columns([1, 1.1], gap="large")
    with left:
        st.markdown(f"{ui.chip_html(s.key)}", unsafe_allow_html=True)
        st.markdown(f"**{row['ticker']}**")
        st.caption(f"{s.rule}. Trade: {s.trade.lower()}.")
        kv = [
            ("Detected", ago(row["detected_at"])),
            ("Legs", integer(row["n_legs"])),
            ("Executable size", integer(row["contracts"]) + " contracts" if pd.notna(row["contracts"]) else EM_DASH),
            ("Depth confidence", row["confidence"] or EM_DASH),
            ("Source", "WebSocket L2 scanner" if opp.get("source") == "websocket" else "REST scanner"),
        ]
        if opp.get("duration_s"):
            kv.append(("Stayed open", duration(opp["duration_s"])))
        ui.kv_table(kv)
        legs = _leg_rows(opp)
        if legs:
            st.markdown("<div class='kx-side-label'>Leg prices</div>", unsafe_allow_html=True)
            ui.kv_table(legs[:20])
            if len(legs) > 20:
                st.caption(f"+{len(legs) - 20} more legs")
    with right:
        ui.plot(charts.fee_waterfall(float(row["gross_c"]), float(row["fees_c"])), height=260)
        if row["net_c"] > 0:
            st.caption("Clears fees at the quoted size. Profit per set = net edge; it still has to be filled "
                       "on every leg before the book moves.")
        else:
            st.caption("Fees on every leg exceed the gross edge, so this is not an executable arbitrage.")


def _offline_panel(snap: status.Snapshot, stored: pd.DataFrame) -> None:
    reasons = []
    if not snap.has_key:
        reasons.append("the Synthesis L2 feed has no API key (<code>SYNTHESIS_SECRET_KEY</code>)")
    elif not snap.ws_live:
        reasons.append(f"the L2 feed is <b>{ui.esc(snap.feed.label.lower())}</b>")
    if not snap.rest_live:
        reasons.append("the REST scanner has not completed a scan in the last 10 minutes")
    ui.callout(
        "<b>Not scanning right now.</b> Nothing on this page is live because "
        + " and ".join(reasons) + ".",
        tone="warn",
    )
    if not stored.empty:
        st.write("")
        last = stored.iloc[0]
        ui.stat_row([
            ("Stored candidates", f"{len(stored):,}", plural(stored["event"].nunique(), "event")),
            ("Last candidate", ago(last["detected_at"]), str(last["event"])),
            ("Executable after fees", f"{int((stored['net_c'] > 0).sum()):,}",
             "net edge > 0", "pos" if (stored["net_c"] > 0).any() else "dim"),
        ])


def _scope_line(snap: status.Snapshot) -> str:
    if snap.ws_live:
        return (f"{int(snap.ws.get('markets_tracked') or 0):,} order books · "
                f"{float(snap.ws.get('messages_per_sec') or 0):,.0f} msg/s · scanner tick 1s")
    if snap.rest_live:
        r = snap.rest
        return (f"REST polling · {int(r.get('last_events_checked') or 0):,} events last pass · "
                f"{int(r.get('scan_count') or 0):,} scans · every {r.get('fast_interval_s', 3):.0f}s")
    return ""


def render() -> None:
    ui.page_header(
        "Live arbitrage",
        "Candidates found by the scanners in this server session, with the fee and depth verdict for each, "
        "and a count of how many were stopped at every filter gate.",
        eyebrow="Monitor",
    )

    first = status.snapshot()
    if not first.any_live and not detections.session_opportunities():
        ui.pills([(f"Feed · {first.feed.label}", first.feed.tone),
                  (f"Scanner · {first.scanner.label}", first.scanner.tone)])
        stored, _ = detections.load()
        _offline_panel(first, stored)
        return

    f1, f2, f3 = st.columns([2.6, 1.2, 0.8], gap="medium")
    choices = f1.multiselect(
        "Strategies", options=STRATEGY_ORDER, default=[k for k in STRATEGY_ORDER if STRATEGIES[k].executable],
        format_func=lambda k: STRATEGIES[k].name, key="p02_strats",
    )
    min_net = f2.slider("Minimum net edge (¢)", -10.0, 10.0, -10.0, 0.5, key="p02_min_net",
                        help="Below 0 shows fee-rejected candidates too.")
    f3.write("")
    open_only = f3.toggle("Open only", value=False, key="p02_open_only",
                          help="REST candidates that are still on the book")

    run_every = REFRESH_S if st.session_state.get("live_updates", True) else None

    @st.fragment(run_every=run_every)
    def live_panel() -> None:
        snap = status.snapshot()
        opps = detections.session_opportunities()
        df = detections.session_frame(opps)

        ui.pills([
            (f"Feed · {snap.feed.label}", snap.feed.tone),
            (f"Scanner · {snap.scanner.label}", snap.scanner.tone),
            (f"Updated {time.strftime('%H:%M:%S', time.gmtime())} UTC", "muted"),
        ])
        scope = _scope_line(snap)
        if scope:
            st.caption(scope)

        if not snap.any_live and df.empty:
            stored, _ = detections.load()
            _offline_panel(snap, stored)
            return

        view = df
        if choices:
            view = view[view["strategy"].isin(choices)]
        view = view[view["net_c"] >= min_net]
        if open_only and "raw_index" in view:
            view = view[view["raw_index"].map(lambda i: opps[int(i)].get("open", True))]

        s = detections.summary(df)
        last_ts = df["detected_at"].max() if not df.empty else None
        ui.stat_row([
            ("Candidates this session", f"{s['n']:,}", plural(s["events"], "distinct event")),
            ("Executable after fees", f"{s['executable']:,}", "net edge > 0",
             "pos" if s["executable"] else "dim"),
            ("Rejected by fees", f"{s['fee_killed']:,}", "gross > 0, net ≤ 0"),
            ("Best net edge", cents(s["best_net"], signed=True) if s["n"] else EM_DASH,
             f"best gross {cents(s['best_gross'], signed=True)}" if s["n"] else "",
             "pos" if (s["best_net"] or 0) > 0 else ""),
            ("Last candidate", ago(last_ts) if last_ts is not None else "none yet",
             "this session"),
        ])

        ui.section("Candidates", f"{len(view):,} shown")
        if view.empty:
            ui.empty_state(
                "No candidates match",
                "The scanner is running and has not found a violation that matches these filters. "
                "That is the normal state of an efficient market.",
            )
        else:
            event = st.dataframe(
                candidates_table(view),
                hide_index=True, width="stretch", height=min(420, 38 + 35 * len(view)),
                on_select="rerun", selection_mode="single-row", key="p02_table",
                column_config={
                    "Seen": st.column_config.DatetimeColumn(format="HH:mm:ss", width="small"),
                    "Strategy": st.column_config.TextColumn(width="small"),
                    "Legs": st.column_config.NumberColumn(width="small"),
                    "Gross ¢": st.column_config.NumberColumn(format="%+.2f", width="small"),
                    "Fees ¢": st.column_config.NumberColumn(format="%.2f", width="small"),
                    "Net ¢": st.column_config.NumberColumn(format="%+.2f", width="small"),
                    "Size": st.column_config.NumberColumn(format="%d", width="small"),
                },
            )
            rows = (event.selection.rows if event is not None else []) or [0]
            picked = view.iloc[min(rows[0], len(view) - 1)]
            if not event.selection.rows:
                st.caption("Showing the newest candidate. Select a row to inspect another.")
            with st.container(border=True):
                _detail(opps[int(picked["raw_index"])], picked)

        ui.section("Filter gates", "candidates stopped at each gate, last scanner minute")
        funnel = {}
        try:
            from dashboard.live_state import get_live_state
            funnel = get_live_state().get_scanner_funnel()
        except Exception as exc:
            ui.error_state("Scanner funnel", exc)
        if not funnel:
            ui.empty_state("No gate counts yet",
                           "The WebSocket scanner publishes gate counts once a minute while the L2 feed is live.")
        else:
            st.dataframe(
                gate_table(funnel), hide_index=True, width="stretch",
                column_config={c: st.column_config.NumberColumn(c, format="localized", width="small")
                               for c in GATE_COLUMNS},
            )
            st.caption("CE collectively exhaustive · ME mutually exclusive · TH threshold ladder · "
                       "CMP YES/NO complement. A blank cell means the gate does not apply to that strategy.")

    live_panel()
