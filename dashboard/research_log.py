"""
dashboard/research_log.py
=========================
Loaders for the committed research-scan logs in ``data/``:

* ``scan_summary.jsonl``    one row per full-market scan cycle
* ``price_snapshots.jsonl`` cost of buying every YES leg of each verified
                            exhaustive event, per cycle
* ``near_miss_log.jsonl``   gross-positive candidates on verified events

They are written by ``scripts/autonomous_arb_loop.py`` (the continuous REST
scanner). The schema changed during the run (``me_events`` -> ``me``,
``validated`` -> ``exhaustive``, ``near_misses`` -> ``near``); ``normalise_scans``
maps both to one set of names. Files are read once per modification time.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, Optional

import pandas as pd
import streamlit as st

_log = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SCAN_LOG = DATA_DIR / "scan_summary.jsonl"
PRICE_LOG = DATA_DIR / "price_snapshots.jsonl"
NEAR_LOG = DATA_DIR / "near_miss_log.jsonl"

_SCAN_RENAMES = {
    "me_events": "me", "validated": "exhaustive", "near_misses": "near",
    "total_arbs_cumulative": "total_arbs",
}


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _read_jsonl(path: Path) -> pd.DataFrame:
    rows = []
    if not path.exists():
        return pd.DataFrame()
    with path.open(encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                _log.warning("%s line %d is not valid JSON; skipped", path.name, n)
    return pd.DataFrame(rows)


def normalise_scans(raw: pd.DataFrame) -> pd.DataFrame:
    if raw is None or raw.empty:
        return pd.DataFrame(columns=["cycle", "time", "events", "me", "exhaustive", "arbs", "near", "elapsed"])
    df = raw.rename(columns=_SCAN_RENAMES)
    # Old rows carry both the old and new name after renaming; keep the first non-null.
    df = df.T.groupby(level=0).first().T
    df["time"] = pd.to_datetime(df["time"], utc=True, errors="coerce", format="mixed")
    for c in ("cycle", "events", "me", "exhaustive", "arbs", "near", "elapsed"):
        if c in df:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df.dropna(subset=["time"]).sort_values("time").reset_index(drop=True)


@st.cache_data(show_spinner=False, max_entries=2)
def _scans(_mt: float) -> pd.DataFrame:
    return normalise_scans(_read_jsonl(SCAN_LOG))


@st.cache_data(show_spinner=False, max_entries=2)
def _prices(_mt: float) -> pd.DataFrame:
    df = _read_jsonl(PRICE_LOG)
    if df.empty:
        return df
    df["time"] = pd.to_datetime(df["time"], utc=True, errors="coerce", format="mixed")
    return df.dropna(subset=["time"]).sort_values("time").reset_index(drop=True)


@st.cache_data(show_spinner=False, max_entries=2)
def _near(_mt: float) -> pd.DataFrame:
    df = _read_jsonl(NEAR_LOG)
    if df.empty:
        return df
    df["detected_at"] = pd.to_datetime(df["detected_at"], utc=True, errors="coerce", format="mixed")
    return df


def scans() -> pd.DataFrame:
    return _scans(_mtime(SCAN_LOG))


def price_snapshots() -> pd.DataFrame:
    return _prices(_mtime(PRICE_LOG))


def near_misses() -> pd.DataFrame:
    return _near(_mtime(NEAR_LOG))


def funnel(scan_df: pd.DataFrame, price_df: pd.DataFrame) -> Optional[Dict[str, Any]]:
    """The filter funnel for the research run, from widest to narrowest stage."""
    if scan_df is None or scan_df.empty:
        return None
    last = scan_df.iloc[-1]
    gross_pos = int((price_df["gross_c"] > 0).sum()) if price_df is not None and not price_df.empty else 0
    net_pos = int((price_df["net_c"] > 0).sum()) if price_df is not None and not price_df.empty else 0
    return {
        "cycles": int(len(scan_df)),
        "start": scan_df["time"].min(),
        "end": scan_df["time"].max(),
        "events": int(last.get("events") or 0),
        "me": int(last.get("me") or 0),
        "exhaustive": int(last.get("exhaustive") or 0),
        "gross_positive": gross_pos,
        "net_positive": net_pos,
        "median_scan_s": float(scan_df["elapsed"].median()) if "elapsed" in scan_df else None,
    }


def closest_to_arb(price_df: pd.DataFrame) -> pd.DataFrame:
    """Per verified event: cheapest moment to buy every outcome, best gross/net edge."""
    if price_df is None or price_df.empty:
        return pd.DataFrame(columns=["event", "min_cost", "best_gross", "best_net", "cycles"])
    g = price_df.groupby("event")
    out = pd.DataFrame({
        "min_cost": g["total_ya"].min(),
        "best_gross": g["gross_c"].max(),
        "best_net": g["net_c"].max(),
        "cycles": g.size(),
    }).reset_index()
    return out.sort_values("best_net", ascending=False).reset_index(drop=True)
