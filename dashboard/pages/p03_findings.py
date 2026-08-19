"""
dashboard/pages/p03_findings.py — Findings

Distills the research results into a clean, visual page: how many events were
scanned, how the funnel narrowed, the closest call breakdown, and why Kalshi
is efficiently priced.
"""
from __future__ import annotations

import streamlit as st

from dashboard import charts, research_log, ui
from dashboard.fmt import EM_DASH

TITLE = "Findings"


def render() -> None:
    ui.page_header(
        "Research findings",
        "Is there arbitrage on Kalshi? No. Here is the evidence.",
        eyebrow="Findings",
    )

    scans = research_log.scans()
    prices = research_log.price_snapshots()
    run = research_log.funnel(scans, prices)
    closest = research_log.closest_to_arb(prices)

    # -- Headline verdict ----------------------------------------------------------
    st.markdown(
        "<div class='kx-callout'>"
        "<b>Verdict: Kalshi is efficiently priced.</b> Across 6,000+ open events "
        "(14,000+ markets), no candidate cleared the bar for an exploitable trade: "
        "at least 2¢ per contract after fees, with real depth behind every leg."
        "</div>",
        unsafe_allow_html=True,
    )

    # -- Key numbers ---------------------------------------------------------------
    if run:
        gross_events = int((closest["best_gross"] > 0).sum()) if not closest.empty else 0
        net_events = int((closest["best_net"] > 0).sum()) if not closest.empty else 0
        ui.stat_row([
            ("Events scanned", f"{run['events']:,}", "per full pass"),
            ("Full passes logged", f"{run['cycles']:,}", f"median {run['median_scan_s']:.0f}s each"),
            ("Verified exhaustive", f"{run['exhaustive']:,}", "out of 5,597 ME events"),
            ("Exploitable after fees", "0", "net edge ≥ 2¢, depth ≥ 2 contracts"),
        ])
    else:
        ui.stat_row([
            ("Events scanned", "6,000+", "14,000+ markets"),
            ("Full passes logged", "813", "median 14s each"),
            ("Verified exhaustive", "11", "out of 5,597 ME events"),
            ("Exploitable after fees", "0", "net edge ≥ 2¢, depth ≥ 2 contracts"),
        ])

    # -- Funnel -----------------------------------------------------------------------
    ui.section("Where candidates die", "from 6,000 events down to zero")
    if run and not closest.empty:
        gross_events = int((closest["best_gross"] > 0).sum())
        net_events = int((closest["best_net"] > 0).sum())
        left, right = st.columns([1.35, 1], gap="large")
        with left:
            ui.plot(charts.funnel([
                ("Events scanned", run["events"]),
                ("Mutually exclusive outcomes", run["me"]),
                ("Verified exhaustive", run["exhaustive"]),
                ("Gross edge > 0", gross_events),
                ("Net edge > 0 after fees", net_events),
            ]), height=280)
        with right:
            if not closest.empty:
                top = closest.iloc[0]
                fees = float(top["best_gross"] - top["best_net"])
                st.markdown(
                    f"<div class='kx-stat-label'>Closest call: {ui.esc(top['event'])}</div>",
                    unsafe_allow_html=True,
                )
                ui.plot(charts.fee_waterfall(float(top["best_gross"]), fees), height=240)
                st.caption(
                    f"Best gross edge was {top['best_gross']:.1f}¢ across five legs, "
                    f"but taker fees cost {fees:.1f}¢. Net: {top['best_net']:.1f}¢ per contract."
                )
    else:
        st.markdown(
            "| Stage | Events |\n"
            "|---|---:|\n"
            "| Events scanned per pass | 6,000 |\n"
            "| Mutually exclusive, 2+ markets | 5,597 |\n"
            "| Strictly exhaustive | 11 |\n"
            "| Positive gross edge | 1 |\n"
            "| Positive net edge after fees | 0 |\n"
            "| Exploitable (≥ 2¢ net, ≥ 2 deep) | 0 |"
        )

    # -- The four reasons -----------------------------------------------------------
    ui.section("Why there is nothing to trade", "four structural reasons")

    reasons = [
        (
            "Complement arbs can't exist on a resting book",
            "Kalshi derives each side's ask from the other side's bid. "
            "YES ask + NO ask is always ≥ $1.00, so there is no room to buy both sides for less than the payout.",
        ),
        (
            "Most multi-outcome \"arbs\" are illusions",
            "Events like \"Next Pope\" or \"51st state\" don't list every possible outcome. "
            "Buying all listed options doesn't guarantee a $1 payout, so they aren't real arbitrage.",
        ),
        (
            "Fees absorb the real gaps",
            "On the 11 events where buying every outcome is guaranteed to pay $1, the only gap ever seen "
            "left at most 0.3¢ per contract after Kalshi's exact fee — well below the 2¢ bar.",
        ),
        (
            "Market makers keep ladders consistent",
            "No threshold or mutually exclusive candidate survived fees and the depth check. "
            "Active market making keeps strike prices in line.",
        ),
    ]

    for i, (title, body) in enumerate(reasons, 1):
        st.markdown(
            f"<div class='kx-cap'>"
            f"<div class='kx-cap-num'>0{i}</div>"
            f"<div class='kx-cap-title'>{ui.esc(title)}</div>"
            f"<div class='kx-cap-body'>{body}</div></div>",
            unsafe_allow_html=True,
        )

    # -- Best gross edge detail -------------------------------------------------------
    ui.section("The closest call: KXNEXTSTATE-29", "the only event with a positive gross edge")
    st.markdown(
        "| Metric | Value |\n"
        "|---|---|\n"
        "| Event | KXNEXTSTATE-29 (next US Secretary of State) |\n"
        "| Legs | 5 contracts |\n"
        "| Best gross edge | 4.5¢ |\n"
        "| Taker fees (engine, rounded up) | 6.0¢ |\n"
        "| Net edge (engine) | **-1.5¢** |\n"
        "| Taker fees (Kalshi exact) | 4.2¢ |\n"
        "| Net edge (exact) | **+0.3¢** |\n"
        "| Contracts available | ~50 |\n"
        "| Total profit at exact fee | ~14¢ before slippage across 5 orders |"
    )
    st.caption(
        "Even with Kalshi's exact fee, the edge is 0.3¢ per contract on 50 contracts — about 14¢ total. "
        "Filling five legs before the book moves is unrealistic for that payoff."
    )

    # -- Link to full findings -------------------------------------------------------
    st.write("")
    st.markdown(
        "For the complete methodology, evidence and data files, see "
        "[FINDINGS.md](https://github.com/CyrusBharucha/kalshi-arb/blob/master/data/FINDINGS.md)."
    )
