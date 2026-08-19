"""
dashboard/styles.py
===================
Design tokens, global CSS and the Plotly theme for the dashboard.

The Streamlit theme itself (fonts, widget colors, dataframe colors) lives in
``.streamlit/config.toml``; the hex values there mirror the tokens below, so
change both together. This module only adds what the theme cannot express:
the custom component classes used by ``dashboard/ui.py`` and a few layout
tweaks.

Color roles
-----------
* Surfaces/ink: BG, PANEL, PANEL2, BORDER, TEXT, TEXT2, TEXT3.
* Status (state only, always paired with a label): GOOD, WARN, SERIOUS, BAD.
* Strategy identity (categorical, fixed order, validated for color-vision
  deficiency against PANEL): see ``STRATEGY_COLORS``.
* Signed values in text: POS / NEG.
"""
from __future__ import annotations

import functools
from typing import Any, Dict

# -- Surfaces & ink -------------------------------------------------------------
BG = "#0A0D12"        # page
BG2 = "#0E1218"       # sidebar
PANEL = "#11151C"     # cards, chart surface
PANEL2 = "#161B24"    # raised / hover / table header
BORDER = "#232B36"    # hairline
BORDER2 = "#1A2029"   # faint hairline (row dividers)
TEXT = "#E6EAF0"      # primary ink
TEXT2 = "#9AA4B2"     # secondary ink (labels, axis titles)
TEXT3 = "#6B7685"     # tertiary ink (captions, units)

# -- Status (never used for series identity) -------------------------------------
GOOD = "#22C55E"
WARN = "#FBB315"
SERIOUS = "#F18A59"
BAD = "#EF4444"
MUTED = "#6B7685"

# -- Signed numbers in text -------------------------------------------------------
POS = "#3FCB6B"
NEG = "#EB6263"

# -- Accent -------------------------------------------------------------------------
ACCENT = "#4C9AFF"

# Legacy names kept because boc_panel and older tests import them.
GREEN = GOOD
RED = BAD
AMBER = WARN
BLUE = ACCENT
CYAN = "#22B8CF"
PURPLE = "#9887EF"
GREEN_DIM = "#123D24"
RED_DIM = "#3D1518"
AMBER_DIM = "#3D2E0A"
BLUE_DIM = "#132A4A"

# -- Categorical: one fixed hue per strategy (validated palette, dark mode) -------
# Order matters: it was checked for adjacent-pair CVD separation on PANEL.
STRATEGY_COLORS: Dict[str, str] = {
    "collectively_exhaustive": "#338CED",  # blue
    "mutually_exclusive": "#E76624",       # orange
    "threshold_order": "#00A888",          # aqua
    "superset": "#D28E05",                 # amber-yellow
    "yes_no_complement": "#E24D8B",        # magenta
}
OTHER_COLOR = "#8B95A3"

FONT_SANS = "Inter, -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif"
FONT_MONO = "'JetBrains Mono', 'SFMono-Regular', Menlo, Consolas, monospace"


@functools.lru_cache(maxsize=1)
def inject_css() -> str:
    """Return the global <style> block. Computed once per process."""
    return f"""
<style>
/* ---------- Layout ---------------------------------------------------------- */
.block-container {{
    padding-top: 2.2rem;
    padding-bottom: 3rem;
    max-width: 1480px;
}}
[data-testid="stHeader"] {{ background: transparent; }}
[data-testid="stSidebarHeader"] {{ padding-bottom: 0; }}
footer {{ visibility: hidden; }}
[data-testid="stSidebarCollapseButton"] {{ display: none; }}

/* Numbers line up in every table and metric */
[data-testid="stMetricValue"], [data-testid="stDataFrame"], .kx-num {{
    font-variant-numeric: tabular-nums;
}}
[data-testid="stMetricValue"] {{ font-family: {FONT_MONO}; letter-spacing: -0.01em; }}
[data-testid="stMetricLabel"] p {{
    font-size: 0.72rem; color: {TEXT2}; text-transform: uppercase; letter-spacing: 0.06em;
    font-weight: 500;
}}
[data-testid="stMetric"] {{ min-height: 0; }}

/* Captions a touch quieter */
[data-testid="stCaptionContainer"] {{ color: {TEXT3}; }}

/* Tabs: breathing room above, no heavy chrome */
[data-testid="stTabs"] {{ margin-top: 1.2rem; }}
[data-testid="stTabs"] button[role="tab"] p {{ font-size: 0.86rem; font-weight: 500; }}

/* Expander header weight */
[data-testid="stExpander"] summary p {{ font-weight: 500; }}

/* ---------- Page header ------------------------------------------------------- */
.kx-eyebrow {{
    font-size: 0.7rem; letter-spacing: 0.12em; text-transform: uppercase;
    color: {ACCENT}; font-weight: 600; margin-bottom: 0.3rem;
}}
.kx-title {{
    font-size: 1.6rem; font-weight: 600; color: {TEXT}; line-height: 1.2; margin: 0;
}}
.kx-subtitle {{
    font-size: 0.92rem; color: {TEXT2}; margin-top: 0.35rem; max-width: 900px; line-height: 1.5;
}}
.kx-header {{ margin-bottom: 1.1rem; }}

/* ---------- Section label ----------------------------------------------------- */
.kx-section {{
    display: flex; align-items: baseline; gap: 0.75rem;
    margin: 1.6rem 0 0.6rem 0; padding-bottom: 0.45rem; border-bottom: 1px solid {BORDER};
}}
.kx-section h3 {{
    font-size: 0.95rem !important; font-weight: 600 !important; color: {TEXT} !important;
    margin: 0 !important; padding: 0 !important;
}}
.kx-section span {{ font-size: 0.8rem; color: {TEXT3}; }}

/* ---------- Status pills ------------------------------------------------------ */
.kx-pill {{
    display: inline-flex; align-items: center; gap: 0.4rem;
    padding: 0.18rem 0.6rem; border-radius: 999px; font-size: 0.74rem; font-weight: 500;
    border: 1px solid {BORDER}; background: {PANEL}; color: {TEXT2}; white-space: nowrap;
}}
.kx-pill .kx-dot {{ width: 7px; height: 7px; border-radius: 50%; display: inline-block; }}
.kx-pill.good   {{ color: {GOOD};    border-color: {GOOD}40;    background: {GOOD}12; }}
.kx-pill.warn   {{ color: {WARN};    border-color: {WARN}40;    background: {WARN}12; }}
.kx-pill.bad    {{ color: {BAD};     border-color: {BAD}40;     background: {BAD}12; }}
.kx-pill.muted  {{ color: {TEXT2}; }}
.kx-pill.good .kx-dot  {{ background: {GOOD}; box-shadow: 0 0 0 3px {GOOD}26; }}
.kx-pill.warn .kx-dot  {{ background: {WARN}; }}
.kx-pill.bad .kx-dot   {{ background: {BAD}; }}
.kx-pill.muted .kx-dot {{ background: {MUTED}; }}
.kx-pillrow {{ display: flex; flex-wrap: wrap; gap: 0.45rem; margin: 0.2rem 0 0.4rem 0; }}

/* ---------- Strategy chip ----------------------------------------------------- */
.kx-chip {{
    display: inline-flex; align-items: center; gap: 0.35rem; font-size: 0.75rem;
    color: {TEXT}; font-weight: 500; white-space: nowrap;
}}
.kx-chip i {{ width: 8px; height: 8px; border-radius: 2px; display: inline-block; }}

/* ---------- Stat card (custom KPI with footnote) ----------------------------- */
.kx-stat {{
    background: {PANEL}; border: 1px solid {BORDER}; border-radius: 8px;
    padding: 0.85rem 1rem 0.8rem 1rem; height: 100%; margin-bottom: 0.75rem;
}}
.kx-stat-label {{
    font-size: 0.7rem; color: {TEXT2}; text-transform: uppercase; letter-spacing: 0.07em;
    font-weight: 500;
}}
.kx-stat-value {{
    font-family: {FONT_MONO}; font-size: 1.5rem; color: {TEXT}; margin-top: 0.3rem;
    font-variant-numeric: tabular-nums; line-height: 1.2; white-space: nowrap;
    overflow: hidden; text-overflow: ellipsis;
}}
.kx-stat-value.pos {{ color: {POS}; }}
.kx-stat-value.neg {{ color: {NEG}; }}
.kx-stat-value.dim {{ color: {TEXT3}; }}
.kx-stat-foot {{ font-size: 0.75rem; color: {TEXT3}; margin-top: 0.25rem; line-height: 1.35; }}

/* ---------- Capability card (overview) ---------------------------------------- */
.kx-cap {{
    background: {PANEL}; border: 1px solid {BORDER}; border-radius: 10px;
    padding: 1.05rem 1.15rem; height: 100%;
}}
.kx-cap-num {{ font-size: 0.7rem; color: {ACCENT}; font-weight: 600; letter-spacing: 0.1em; }}
.kx-cap-title {{ font-size: 1rem; color: {TEXT}; font-weight: 600; margin: 0.3rem 0 0.45rem 0; }}
.kx-cap-body {{ font-size: 0.84rem; color: {TEXT2}; line-height: 1.5; }}
.kx-cap-metric {{
    margin-top: 0.8rem; padding-top: 0.7rem; border-top: 1px solid {BORDER2};
    display: flex; justify-content: space-between; align-items: baseline; gap: 0.5rem;
}}
.kx-cap-metric b {{ font-family: {FONT_MONO}; font-size: 1.15rem; color: {TEXT}; font-weight: 500; }}
.kx-cap-metric span {{ font-size: 0.75rem; color: {TEXT3}; text-align: right; }}

/* ---------- Callout ------------------------------------------------------------ */
.kx-callout {{
    border: 1px solid {BORDER}; border-left: 3px solid {ACCENT}; background: {PANEL};
    border-radius: 6px; padding: 0.8rem 1rem; font-size: 0.86rem; color: {TEXT2}; line-height: 1.55;
}}
.kx-callout b {{ color: {TEXT}; font-weight: 600; }}
.kx-callout.warn {{ border-left-color: {WARN}; }}
.kx-callout.good {{ border-left-color: {GOOD}; }}
.kx-callout.bad  {{ border-left-color: {BAD}; }}

/* ---------- Empty state -------------------------------------------------------- */
.kx-empty {{
    border: 1px dashed {BORDER}; border-radius: 8px; padding: 1.6rem 1.2rem; text-align: center;
    background: {PANEL}80;
}}
.kx-empty-title {{ color: {TEXT}; font-weight: 500; font-size: 0.92rem; }}
.kx-empty-body {{ color: {TEXT3}; font-size: 0.82rem; margin-top: 0.35rem; line-height: 1.5; }}

/* ---------- Markdown tables reset (Streamlit styles <table> in markdown) ---------- */
.kx-kv, .kx-kv tr, .kx-kv td, .kx-table, .kx-table tr, .kx-table td, .kx-table th,
.kx-ladder, .kx-ladder tr, .kx-ladder td, .kx-ladder th {{
    border-left: none !important; border-right: none !important; border-top: none !important;
    background: transparent;
}}
.kx-kv, .kx-table, .kx-ladder {{ margin: 0 !important; display: table; }}

/* ---------- Key/value list ------------------------------------------------------ */
.kx-kv {{ width: 100%; border-collapse: collapse; font-size: 0.84rem; }}
.kx-kv td {{ padding: 0.42rem 0 !important; border-bottom: 1px solid {BORDER2} !important; vertical-align: top; }}
.kx-kv tr:last-child td {{ border-bottom: none !important; }}
.kx-kv td:first-child {{ color: {TEXT2}; white-space: nowrap; padding-right: 1rem !important; }}
.kx-kv td:last-child {{
    color: {TEXT}; text-align: right; font-family: {FONT_MONO}; font-size: 0.8rem;
    font-variant-numeric: tabular-nums;
}}

/* ---------- Simple HTML table ------------------------------------------------------ */
.kx-table {{ width: 100%; border-collapse: collapse; font-size: 0.84rem; }}
.kx-table th {{
    text-align: left; font-size: 0.7rem; color: {TEXT2}; text-transform: uppercase;
    letter-spacing: 0.06em; font-weight: 500; padding: 0.5rem 0.75rem; border-bottom: 1px solid {BORDER} !important;
    background: {PANEL};
}}
.kx-table td {{ padding: 0.55rem 0.75rem; border-bottom: 1px solid {BORDER2} !important; color: {TEXT2}; vertical-align: top; }}
.kx-table tr:last-child td {{ border-bottom: none !important; }}
.kx-table .r {{ text-align: right; }}
.kx-table .num {{ font-family: {FONT_MONO}; color: {TEXT}; font-variant-numeric: tabular-nums; }}
.kx-table-wrap {{ border: 1px solid {BORDER}; border-radius: 8px; overflow: hidden; }}

/* ---------- Order book ladder ---------------------------------------------------- */
.kx-ladder {{ width: 100%; border-collapse: collapse; font-family: {FONT_MONO}; font-size: 0.8rem; }}
.kx-ladder th {{
    font-family: {FONT_SANS}; font-size: 0.68rem; color: {TEXT2}; text-transform: uppercase;
    letter-spacing: 0.06em; font-weight: 500; padding: 0.4rem 0.6rem; border-bottom: 1px solid {BORDER} !important;
}}
.kx-ladder td {{ border-bottom: none !important; padding: 0.3rem 0.6rem; position: relative; font-variant-numeric: tabular-nums; }}
.kx-ladder td.r {{ text-align: right; }}
.kx-ladder .bar {{ position: absolute; top: 3px; bottom: 3px; opacity: 0.18; border-radius: 2px; }}
.kx-ladder .bid {{ color: {POS}; }}
.kx-ladder .ask {{ color: {NEG}; }}
.kx-ladder tr.mid td {{
    text-align: center; color: {TEXT2}; font-size: 0.74rem; border-top: 1px solid {BORDER};
    border-bottom: 1px solid {BORDER}; background: {PANEL2};
}}

/* ---------- Sidebar ------------------------------------------------------------------ */
.kx-brand {{ display: flex; align-items: center; gap: 0.6rem; margin: 0.1rem 0 0.2rem 0; }}
.kx-brand-mark {{
    width: 30px; height: 30px; border-radius: 7px; display: grid; place-items: center;
    background: linear-gradient(135deg, {ACCENT}, #00A888); color: #0A0D12; font-weight: 700; font-size: 0.9rem;
}}
.kx-brand-name {{ font-weight: 600; color: {TEXT}; font-size: 0.98rem; line-height: 1.1; }}
.kx-brand-sub {{ font-size: 0.72rem; color: {TEXT3}; }}
.kx-side-label {{
    font-size: 0.68rem; color: {TEXT3}; text-transform: uppercase; letter-spacing: 0.09em;
    margin: 0.6rem 0 0.35rem 0; font-weight: 500;
}}
.kx-side-row {{
    display: flex; justify-content: space-between; align-items: center; font-size: 0.8rem;
    padding: 0.22rem 0; color: {TEXT2};
}}
.kx-side-row b {{ font-weight: 500; display: inline-flex; align-items: center; gap: 0.35rem; }}
.kx-side-row b i {{ width: 7px; height: 7px; border-radius: 50%; display: inline-block; }}
.kx-side-foot {{ font-size: 0.74rem; color: {TEXT3}; line-height: 1.6; }}
.kx-side-foot a {{ color: {TEXT2}; }}
</style>
"""


# -- Plotly ---------------------------------------------------------------------------

def _deep_merge(base: dict, override: dict) -> dict:
    """Recursively merge override into a copy of base."""
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def plotly_dark_layout(**overrides: Any) -> Dict[str, Any]:
    """Return the shared Plotly layout: transparent surfaces, hairline grid,
    recessive axes, unified hover. Keyword arguments deep-merge over it."""
    axis = dict(
        gridcolor=BORDER2,
        linecolor=BORDER,
        zerolinecolor=BORDER,
        tickfont=dict(color=TEXT2, size=11, family=FONT_MONO),
        showline=False,
        ticks="",
    )
    base: Dict[str, Any] = dict(
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family=FONT_SANS, color=TEXT2, size=12),  # also styles axis titles
        margin=dict(l=8, r=8, t=28, b=8),
        xaxis=dict(axis),
        yaxis=dict(axis),
        hoverlabel=dict(
            bgcolor=PANEL2, bordercolor=BORDER, font=dict(family=FONT_SANS, color=TEXT, size=12),
        ),
        legend=dict(
            orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0,
            font=dict(color=TEXT2, size=11), bgcolor="rgba(0,0,0,0)",
        ),
        colorway=list(STRATEGY_COLORS.values()),
        bargap=0.25,
    )
    return _deep_merge(base, overrides)
