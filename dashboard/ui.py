"""
dashboard/ui.py
===============
Reusable Streamlit building blocks so every page shares one look:
page headers, section labels, stat cards, status pills, callouts,
empty / error states, key-value lists and Plotly rendering.

All HTML is built from escaped strings; anything that comes from data goes
through ``esc``.
"""
from __future__ import annotations

import html
import logging
from typing import Iterable, Optional, Sequence, Tuple

import streamlit as st

from dashboard.fmt import strategy
from dashboard.styles import plotly_dark_layout

_log = logging.getLogger(__name__)

PLOTLY_CONFIG = {"displayModeBar": False, "responsive": True}


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def _md(markup: str) -> None:
    st.markdown(markup, unsafe_allow_html=True)


# -- Headers ---------------------------------------------------------------------

def page_header(title: str, subtitle: str = "", eyebrow: str = "") -> None:
    parts = ["<div class='kx-header'>"]
    if eyebrow:
        parts.append(f"<div class='kx-eyebrow'>{esc(eyebrow)}</div>")
    parts.append(f"<h1 class='kx-title'>{esc(title)}</h1>")
    if subtitle:
        parts.append(f"<div class='kx-subtitle'>{esc(subtitle)}</div>")
    parts.append("</div>")
    _md("".join(parts))


def section(title: str, note: str = "") -> None:
    note_html = f"<span>{esc(note)}</span>" if note else ""
    _md(f"<div class='kx-section'><h3>{esc(title)}</h3>{note_html}</div>")


# -- Status ---------------------------------------------------------------------------

def pill_html(label: str, tone: str = "muted") -> str:
    tone = tone if tone in ("good", "warn", "bad", "muted") else "muted"
    return f"<span class='kx-pill {tone}'><span class='kx-dot'></span>{esc(label)}</span>"


def pills(items: Iterable[Tuple[str, str]]) -> None:
    """Render a row of (label, tone) status pills."""
    _md("<div class='kx-pillrow'>" + "".join(pill_html(l, t) for l, t in items) + "</div>")


def chip_html(strategy_key: str, label: Optional[str] = None) -> str:
    s = strategy(strategy_key)
    return (f"<span class='kx-chip'><i style='background:{s.color}'></i>"
            f"{esc(label or s.name)}</span>")


# -- Cards ---------------------------------------------------------------------------

def stat_html(label: str, value: str, foot: str = "", tone: str = "") -> str:
    tone_cls = f" {tone}" if tone in ("pos", "neg", "dim") else ""
    foot_html = f"<div class='kx-stat-foot'>{esc(foot)}</div>" if foot else ""
    return (f"<div class='kx-stat'><div class='kx-stat-label'>{esc(label)}</div>"
            f"<div class='kx-stat-value{tone_cls}' title='{esc(value)}'>{esc(value)}</div>"
            f"{foot_html}</div>")


def stat_row(stats: Sequence[Tuple], gap: str = "small") -> None:
    """Render stat cards in equal columns. Each item: (label, value[, foot[, tone]])."""
    if not stats:
        return
    cols = st.columns(len(stats), gap=gap)
    for col, item in zip(cols, stats):
        label, value, *rest = item
        foot = rest[0] if rest else ""
        tone = rest[1] if len(rest) > 1 else ""
        with col:
            _md(stat_html(label, value, foot, tone))


def callout(body_html: str, tone: str = "") -> None:
    """A bordered note. ``body_html`` is trusted markup built by the caller."""
    tone_cls = f" {tone}" if tone in ("warn", "good", "bad") else ""
    _md(f"<div class='kx-callout{tone_cls}'>{body_html}</div>")


def empty_state(title: str, body: str = "") -> None:
    body_html = f"<div class='kx-empty-body'>{esc(body)}</div>" if body else ""
    _md(f"<div class='kx-empty'><div class='kx-empty-title'>{esc(title)}</div>{body_html}</div>")


def error_state(what: str, exc: BaseException) -> None:
    """Show a contained error for one panel instead of breaking the page."""
    _log.warning("%s failed: %s", what, exc, exc_info=True)
    st.error(f"{what} could not be loaded: {type(exc).__name__}: {exc}", icon=":material/error:")


def kv_table(rows: Iterable[Tuple[str, str]]) -> None:
    body = "".join(f"<tr><td>{esc(k)}</td><td>{esc(v)}</td></tr>" for k, v in rows)
    _md(f"<table class='kx-kv'>{body}</table>")


# -- Charts ----------------------------------------------------------------------------

def plot(fig, height: int = 320, key: Optional[str] = None, **layout) -> None:
    """Apply the shared theme and render a Plotly figure full-width."""
    own = fig.layout.to_plotly_json()
    fig.update_layout(**plotly_dark_layout(height=height))
    fig.update_layout(own)  # figure-specific settings win over the theme
    if layout:
        fig.update_layout(**layout)
    st.plotly_chart(fig, width="stretch", config=PLOTLY_CONFIG, key=key)
