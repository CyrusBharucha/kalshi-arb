"""Unit tests for dashboard/detections.py and dashboard/research_log.py."""
from __future__ import annotations

import json
import sqlite3
import time

import pandas as pd
import pytest

from dashboard import detections, research_log


def _raw(rows):
    cols = ["detected_at", "strategy_type", "ticker", "legs", "gross_edge_cents", "fees_cents",
            "net_edge_cents", "executable_contracts", "confidence"]
    return pd.DataFrame(rows, columns=cols)


@pytest.fixture
def frame():
    raw = _raw([
        ("2026-11-01T09:16:14Z", "collectively_exhaustive", "KXNEXTSTATE-29",
         json.dumps(["A", "B", "C", "D", "E"]), 2.5, 6.0, -3.5, 100, "HIGH"),
        ("2026-11-01T10:00:00Z", "collectively_exhaustive", "KXNEXTSTATE-29", None, 4.5, 6.0, -1.5, 50, "HIGH"),
        ("2026-11-02T06:00:00+00:00", "threshold_order", "KXWTI-26DEC10-T57 / KXWTI-26DEC10-T58",
         None, 4.0, 3.0, 1.0, 22, "MED"),
        ("2026-11-02T07:00:00Z", "mutually_exclusive", "KXNBA-26-LAL", None, 5.0, 2.0, 3.0, 10, "LOW"),
    ])
    return detections.normalise(raw, "sqlite")


class TestNormalise:
    def test_columns(self, frame):
        assert list(frame.columns) == detections.COLUMNS

    def test_sports_dropped(self, frame):
        assert not frame["ticker"].str.startswith("KXNBA").any()
        assert len(frame) == 3

    def test_utc_datetimes(self, frame):
        assert str(frame["detected_at"].dt.tz) == "UTC"

    def test_leg_counts(self, frame):
        legs = dict(zip(frame["detected_at"].dt.hour, frame["n_legs"]))
        assert legs[9] == 5          # from JSON legs list
        assert legs[10] == 1         # single ticker, no legs
        assert legs[6] == 2          # "A / B" pair ticker

    def test_event_from_pair(self, frame):
        assert "KXWTI-26DEC10" in set(frame["event"])

    def test_empty(self):
        df = detections.normalise(pd.DataFrame(), "neon")
        assert df.empty and list(df.columns) == detections.COLUMNS

    def test_bad_timestamp_rows_dropped(self):
        raw = _raw([("garbage", "superset", "X-1-A", None, 1, 1, 0, 1, "")])
        assert detections.normalise(raw, "sqlite").empty


class TestFromSession:
    def test_ws_and_rest_shapes(self):
        now = time.time()
        opps = [
            {"ticker": "KXA-1-B", "strategy": "threshold_order", "gross_edge_cents": 3, "fees_cents": 2,
             "net_edge_cents": 1, "executable_contracts": 5, "detected_at_ts": now, "legs": ["x", "y"]},
            {"event_ticker": "KXB-2", "strategy": "collectively_exhaustive", "gross_edge_cents": 2,
             "total_fees_cents": 4, "net_edge_cents": -2, "max_contracts": 9, "opened_at": now - 60,
             "tickers": ["a", "b", "c"]},
            {"strategy": "superset"},  # no ticker: skipped
        ]
        df = detections.from_session(opps)
        assert len(df) == 2
        assert set(df["source"]) == {"session"}
        rest_row = df[df["ticker"] == "KXB-2"].iloc[0]
        assert rest_row["fees_c"] == 4 and rest_row["contracts"] == 9 and rest_row["n_legs"] == 3
        assert list(df["raw_index"]) == [0, 1]

    def test_empty(self):
        assert detections.from_session([]).empty


class TestAggregates:
    def test_summary(self, frame):
        s = detections.summary(frame)
        assert s["n"] == 3
        assert s["executable"] == 1
        assert s["fee_killed"] == 2
        assert s["best_net"] == 1.0
        assert s["best_gross"] == 4.5
        assert s["survival"] == pytest.approx(1 / 3)

    def test_summary_empty(self):
        s = detections.summary(detections.empty_frame())
        assert s["n"] == 0 and s["best_net"] is None and s["survival"] is None

    def test_daily_counts(self, frame):
        d = detections.daily_counts(frame)
        assert d["n"].sum() == 3
        assert set(d.columns) == {"day", "strategy", "n"}

    def test_by_event(self, frame):
        ev = detections.by_event(frame)
        top = ev.iloc[0]
        assert top["event"] == "KXWTI-26DEC10"          # best net first
        state = ev[ev["event"] == "KXNEXTSTATE-29"].iloc[0]
        assert state["sightings"] == 2 and state["best_gross"] == 4.5 and state["n_legs"] == 5

    def test_hour_of_day_zero_filled(self, frame):
        h = detections.hour_of_day(frame)
        assert len(h) == 24 and h["n"].sum() == 3


class TestSqliteLoad:
    def test_reads_full_history_not_deduped(self, tmp_path, monkeypatch):
        """The old store query kept only the newest row per ticker; history needs every sighting."""
        import dashboard.live_arb_store as store
        conn = sqlite3.connect(str(tmp_path / "x.db"), check_same_thread=False)
        conn.execute("""CREATE TABLE live_arbs (id INTEGER PRIMARY KEY, detected_at TEXT, strategy_type TEXT,
            ticker TEXT, legs TEXT, yes_ask REAL, no_ask REAL, gross_edge_cents REAL, fees_cents REAL,
            net_edge_cents REAL, executable_contracts INTEGER, classification TEXT, confidence TEXT,
            prices_json TEXT, notes TEXT)""")
        recent = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600))
        for gross in (1.0, 2.0, 3.0):
            conn.execute("INSERT INTO live_arbs (detected_at, strategy_type, ticker, gross_edge_cents, "
                         "fees_cents, net_edge_cents, confidence) VALUES (?,?,?,?,?,?,?)",
                         (recent, "collectively_exhaustive", "KXE-1", gross, 4.0, gross - 4.0, "HIGH"))
        conn.execute("INSERT INTO live_arbs (detected_at, strategy_type, ticker, gross_edge_cents, "
                     "fees_cents, net_edge_cents) VALUES (?,?,?,?,?,?)",
                     (recent, "yes_no_complement", "KXE-1-A", 1.0, 2.0, -1.0))
        conn.commit()
        monkeypatch.setattr(store, "_sqlite_conn", conn)
        try:
            df = detections._load_sqlite(30)
        finally:
            conn.close()
        assert len(df) == 3                      # complement excluded, no dedup
        assert sorted(df["gross_c"]) == [1.0, 2.0, 3.0]


class TestResearchLog:
    def test_normalise_both_schemas(self):
        raw = pd.DataFrame([
            {"cycle": 1, "time": "2026-11-01T08:31:59+00:00", "events": 6000, "me_events": 5597,
             "validated": 11, "near_misses": 1, "arbs": 0, "elapsed": 6.2},
            {"cycle": 2, "time": "2026-11-01T08:32:29+00:00", "events": 6000, "me": 5590,
             "exhaustive": 12, "near": 0, "arbs": 0, "elapsed": 7.0},
        ])
        df = research_log.normalise_scans(raw)
        assert list(df["me"]) == [5597, 5590]
        assert list(df["exhaustive"]) == [11, 12]
        assert "me_events" not in df.columns

    def test_funnel_and_closest(self):
        scans = research_log.normalise_scans(pd.DataFrame([
            {"cycle": 1, "time": "2026-11-01T08:00:00Z", "events": 6000, "me": 5597, "exhaustive": 11,
             "arbs": 0, "near": 1, "elapsed": 14.0}]))
        prices = pd.DataFrame({
            "event": ["A", "A", "B"], "total_ya": [0.975, 0.99, 1.3],
            "gross_c": [2.5, 1.0, -30.0], "net_c": [-3.5, -5.0, -45.0],
            "time": pd.to_datetime(["2026-11-01T08:00Z"] * 3, utc=True),
        })
        f = research_log.funnel(scans, prices)
        assert f["events"] == 6000 and f["exhaustive"] == 11
        assert f["gross_positive"] == 2 and f["net_positive"] == 0
        c = research_log.closest_to_arb(prices)
        assert c.iloc[0]["event"] == "A" and c.iloc[0]["min_cost"] == 0.975

    def test_funnel_empty(self):
        assert research_log.funnel(pd.DataFrame(), pd.DataFrame()) is None

    def test_committed_logs_load(self):
        """The research run committed in data/ parses end to end."""
        scans = research_log.scans()
        if scans.empty:
            pytest.skip("research logs not present")
        f = research_log.funnel(scans, research_log.price_snapshots())
        assert f["cycles"] > 0 and f["events"] > 0

    def test_bad_json_line_skipped(self, tmp_path):
        p = tmp_path / "x.jsonl"
        p.write_text('{"a": 1}\nnot json\n\n{"a": 2}\n')
        assert list(research_log._read_jsonl(p)["a"]) == [1, 2]
