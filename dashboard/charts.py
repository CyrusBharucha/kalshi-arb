"""
dashboard/charts.py
===================
Plotly figure builders. Each returns a ``go.Figure`` with data and encodings
only; ``dashboard.ui.plot`` applies the shared theme when rendering.

Conventions: one y-axis per chart, thin marks, strategy colors from the fixed
categorical map, status colors only for good/bad states, hover on every mark.
"""
from __future__ import annotations

import math
from typing import List, Optional, Sequence, Tuple

import pandas as pd
import plotly.graph_objects as go

from dashboard.fmt import STRATEGY_ORDER, strategy
from dashboard.styles import FONT_SANS, ACCENT, BAD, BORDER, GOOD, NEG, PANEL, POS, TEXT, TEXT2, TEXT3

# Ordinal blue ramp (validated palette, dark-mode steps) for funnel stages.
FUNNEL_RAMP = ["#84B9F3", "#519CED", "#338CED", "#2370CD", "#1757AC"]


def funnel(stages: Sequence[Tuple[str, int]]) -> go.Figure:
    """Horizontal bars, widest stage on top, labelled with counts."""
    labels = [s for s, _ in stages]
    values = [v for _, v in stages]
    colors = [FUNNEL_RAMP[min(i, len(FUNNEL_RAMP) - 1)] for i in range(len(stages))]
    text = [f"{v:,}" for v in values]
    fig = go.Figure(go.Bar(
        x=[max(v, 0.5) for v in values], y=labels, orientation="h",
        marker=dict(color=colors, cornerradius=4), text=text, textposition="outside",
        textfont=dict(color=TEXT, size=12), cliponaxis=False,
        hovertemplate="%{y}: %{text}<extra></extra>",
    ))
    fig.update_xaxes(type="log", showgrid=False, showticklabels=False, zeroline=False,
                     range=[-0.6, math.log10(max(values + [10])) * 1.12])
    fig.update_yaxes(autorange="reversed", tickfont=dict(color=TEXT2, size=12, family=FONT_SANS))
    fig.update_layout(margin=dict(l=8, r=16, t=8, b=8), showlegend=False, bargap=0.35)
    return fig


def fee_waterfall(gross_c: float, fees_c: float, label_net: str = "Net edge") -> go.Figure:
    """Gross edge -> fees -> net edge, in cents."""
    net = gross_c - fees_c
    fig = go.Figure(go.Waterfall(
        orientation="v",
        measure=["relative", "relative", "total"],
        x=["Gross edge", "Taker fees", label_net],
        y=[gross_c, -fees_c, net],
        text=[f"{gross_c:+.1f}¢", f"{-fees_c:+.1f}¢", f"{net:+.1f}¢"],
        textposition="outside", textfont=dict(color=TEXT, size=12),
        increasing=dict(marker=dict(color=POS)),
        decreasing=dict(marker=dict(color=NEG)),
        totals=dict(marker=dict(color=GOOD if net > 0 else BAD)),
        connector=dict(line=dict(color=BORDER, width=1)),
        hovertemplate="%{x}: %{text}<extra></extra>",
        cliponaxis=False,
    ))
    fig.add_hline(y=0, line=dict(color=TEXT3, width=1))
    fig.update_yaxes(ticksuffix="¢", zeroline=False)
    fig.update_xaxes(tickfont=dict(family=FONT_SANS, size=12, color=TEXT2), showgrid=False)
    fig.update_layout(showlegend=False, margin=dict(l=8, r=8, t=24, b=8))
    return fig


def daily_detections(daily: pd.DataFrame) -> go.Figure:
    """Stacked bars of detections per day by strategy."""
    fig = go.Figure()
    present = [k for k in STRATEGY_ORDER if k in set(daily["strategy"])]
    present += sorted(set(daily["strategy"]) - set(present))
    for key in present:
        sub = daily[daily["strategy"] == key]
        s = strategy(key)
        fig.add_bar(
            x=sub["day"], y=sub["n"], name=s.name, marker=dict(color=s.color),
            hovertemplate=f"{s.name}<br>%{{x|%b %-d, %Y}}: %{{y:,}}<extra></extra>",
        )
    fig.update_layout(barmode="stack", showlegend=len(present) > 1)
    fig.update_xaxes(type="date", showgrid=False)
    fig.update_yaxes(title_text="detections")
    return fig


def gross_vs_net(df: pd.DataFrame) -> go.Figure:
    """Gross edge against net edge. Repeat sightings at the same prices are merged into
    one marker sized by count. Points below zero were rejected because fees exceed the edge."""
    agg = (df.assign(ok=df["net_c"] > 0)
             .groupby(["gross_c", "net_c", "ok"], as_index=False)
             .agg(n=("event", "size"), event=("event", "first"), fees_c=("fees_c", "median")))
    fig = go.Figure()
    for survived, name, color, symbol in ((False, "Rejected: fees exceed edge", NEG, "x-thin"),
                                          (True, "Executable after fees", POS, "circle")):
        sub = agg[agg["ok"] == survived]
        if sub.empty:
            continue
        size = (8 + 14 * (sub["n"] / max(agg["n"].max(), 1)) ** 0.5).tolist()
        fig.add_scatter(
            x=sub["gross_c"], y=sub["net_c"], mode="markers", name=name,
            marker=dict(color=color, size=size, symbol=symbol, line=dict(width=2, color=color)),
            customdata=sub[["event", "fees_c", "n"]].to_numpy(),
            hovertemplate=("%{customdata[0]}<br>gross %{x:+.1f}¢ · fees %{customdata[1]:.1f}¢"
                           "<br>net %{y:+.1f}¢ · %{customdata[2]:,} sightings<extra></extra>"),
        )
    fig.add_hline(y=0, line=dict(color=TEXT3, width=1))
    fig.update_xaxes(title_text="gross edge (¢ per set)", ticksuffix="¢", zeroline=False)
    fig.update_yaxes(title_text="net edge after fees", ticksuffix="¢", zeroline=False)
    return fig


def cost_to_complete(prices: pd.DataFrame, highlight: Optional[str] = None) -> go.Figure:
    """Cost of buying every outcome of each verified-exhaustive event over a scan run.

    Below $1.00 is a gross arbitrage; it is only executable once it clears fees.
    """
    fig = go.Figure()
    events = prices.groupby("event")["total_ya"].min().sort_values().index.tolist()
    for ev in events:
        sub = prices[prices["event"] == ev]
        is_hi = ev == highlight
        fig.add_scatter(
            x=sub["time"], y=sub["total_ya"] * 100, mode="lines", name=ev,
            line=dict(width=2 if is_hi else 1, color=ACCENT if is_hi else "#3A4452", shape="hv"),
            hovertemplate=f"{ev}<br>%{{x|%H:%M UTC}}: %{{y:.1f}}¢<extra></extra>",
            showlegend=is_hi,
        )
    fig.add_hline(y=100, line=dict(color=TEXT2, width=1),
                  annotation_text="$1.00 payout", annotation_position="top left",
                  annotation_font=dict(color=TEXT2, size=11))
    fig.update_yaxes(title_text="cost of all YES legs", ticksuffix="¢")
    fig.update_xaxes(showgrid=False)
    return fig


def hourly(hours: pd.DataFrame) -> go.Figure:
    fig = go.Figure(go.Bar(
        x=hours["hour"], y=hours["n"], marker=dict(color=ACCENT, cornerradius=3),
        hovertemplate="%{x}:00 UTC: %{y:,}<extra></extra>",
    ))
    fig.update_xaxes(title_text="hour of day (UTC)", dtick=3, showgrid=False)
    fig.update_yaxes(title_text="detections")
    fig.update_layout(showlegend=False)
    return fig


def depth_chart(bids: List[Tuple[float, float]], asks: List[Tuple[float, float]]) -> go.Figure:
    """Cumulative YES depth: bids step down to the left, asks step up to the right."""
    fig = go.Figure()
    if bids:
        b = sorted(bids, key=lambda x: -x[0])
        cum, xs, ys = 0.0, [], []
        for p, q in b:
            cum += q
            xs.append(p * 100)
            ys.append(cum)
        fig.add_scatter(x=xs, y=ys, mode="lines", line=dict(color=POS, width=2, shape="vh"),
                        fill="tozeroy", fillcolor="rgba(63,203,107,0.12)", name="Bids",
                        hovertemplate="bid ≥ %{x:.1f}¢: %{y:,.0f} contracts<extra></extra>")
    if asks:
        a = sorted(asks, key=lambda x: x[0])
        cum, xs, ys = 0.0, [], []
        for p, q in a:
            cum += q
            xs.append(p * 100)
            ys.append(cum)
        fig.add_scatter(x=xs, y=ys, mode="lines", line=dict(color=NEG, width=2, shape="vh"),
                        fill="tozeroy", fillcolor="rgba(235,98,99,0.12)", name="Asks",
                        hovertemplate="ask ≤ %{x:.1f}¢: %{y:,.0f} contracts<extra></extra>")
    fig.update_xaxes(title_text="YES price", ticksuffix="¢")
    fig.update_yaxes(title_text="cumulative contracts")
    return fig


def probability_curve(curve: pd.DataFrame, contracts: pd.DataFrame, reference: float,
                      ref_label: str, unit: str) -> go.Figure:
    """Model P(X > k) line with Kalshi above-strike contracts as bid/ask ranges."""
    fig = go.Figure()
    fig.add_scatter(
        x=curve["strike"], y=curve["p_above"] * 100, mode="lines", name="Model P(above strike)",
        line=dict(color=ACCENT, width=2),
        hovertemplate=f"strike %{{x:.4g}}{unit}: %{{y:.1f}}%<extra>model</extra>",
    )
    if contracts is not None and not contracts.empty:
        c = contracts
        fig.add_scatter(
            x=c["strike"], y=c["mid"] * 100, mode="markers", name="Kalshi YES (bid–ask)",
            marker=dict(color=TEXT, size=8, line=dict(color=PANEL, width=2)),
            error_y=dict(type="data", symmetric=False, array=(c["ask"] - c["mid"]) * 100,
                         arrayminus=(c["mid"] - c["bid"]) * 100, color=TEXT2, thickness=1.2, width=4),
            customdata=c[["ticker", "bid", "ask", "model"]].to_numpy(),
            hovertemplate=("%{customdata[0]}<br>bid %{customdata[1]:.2f} · ask %{customdata[2]:.2f}"
                           "<br>model %{customdata[3]:.2f}<extra></extra>"),
        )
    fig.add_vline(x=reference, line=dict(color=TEXT3, width=1),
                  annotation_text=ref_label, annotation_position="top",
                  annotation_font=dict(color=TEXT2, size=11))
    fig.update_yaxes(title_text="probability", ticksuffix="%", range=[-3, 103])
    fig.update_xaxes(title_text="strike")
    return fig


def line(df: pd.DataFrame, x: str, y: str, name: str, color: str = ACCENT,
         suffix: str = "", y_title: str = "") -> go.Figure:
    fig = go.Figure(go.Scatter(
        x=df[x], y=df[y], mode="lines", name=name, line=dict(color=color, width=2),
        hovertemplate=f"%{{x|%b %-d}}: %{{y:.4g}}{suffix}<extra></extra>",
    ))
    fig.update_layout(showlegend=False)
    fig.update_yaxes(title_text=y_title, ticksuffix=suffix)
    fig.update_xaxes(showgrid=False)
    return fig
