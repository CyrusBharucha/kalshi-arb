"""Tests for the slim dashboard.data_layer module."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from unittest.mock import MagicMock, patch

import pytest

from dashboard import data_layer as dl


@pytest.fixture
def no_db(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(dl, "database_configured", lambda: False)


def test_import_has_no_side_effects():
    # Importing must not start the warm-up thread.
    import importlib
    mod = importlib.reload(dl)
    assert mod._warmup_started is False


def test_health_without_database_url(no_db, tmp_path, monkeypatch):
    monkeypatch.setattr(dl, "_SQLITE_PATH", tmp_path / "missing.db")
    health = dl.get_system_health()
    assert health["db_connected"] is False
    assert health["db_error"] == "DATABASE_URL not configured"
    assert health["db_mode"] is None


def test_health_sqlite_fallback(no_db, tmp_path, monkeypatch):
    db = tmp_path / "dashboard.db"
    with closing(sqlite3.connect(db)) as c:
        c.execute("CREATE TABLE markets (id)")
        c.executemany("INSERT INTO markets VALUES (?)", [(1,), (2,), (3,)])
        c.execute("CREATE TABLE arbitrage_opportunities (id)")
        c.commit()
    monkeypatch.setattr(dl, "_SQLITE_PATH", db)
    health = dl.get_system_health()
    assert health["db_mode"] == "sqlite"
    assert health["markets_total"] == 3
    assert health["arb_opportunities_open"] == 0
    assert health["relationships_total"] is None  # table absent


def test_health_postgres_row_mapping(monkeypatch):
    monkeypatch.setattr(dl, "database_configured", lambda: True)
    row = (10, 2, 300, 4, 0, "2026-11-01", 50, "120 MB")
    conn = MagicMock()
    conn.execute.return_value.fetchone.return_value = row
    engine = MagicMock()
    engine.connect.return_value.__enter__.return_value = conn
    with patch("engine.database.repository.get_engine", return_value=engine):
        health = dl.get_system_health()
    assert health["db_connected"] is True
    assert health["db_mode"] == "postgres"
    assert health["markets_total"] == 10
    assert health["db_size_mb"] == "120 MB"
    assert health["db_latency_ms"] is not None


def test_health_postgres_failure_falls_back(monkeypatch, tmp_path):
    monkeypatch.setattr(dl, "database_configured", lambda: True)
    monkeypatch.setattr(dl, "_SQLITE_PATH", tmp_path / "missing.db")
    with patch("engine.database.repository.get_engine", side_effect=RuntimeError("down")):
        health = dl.get_system_health()
    assert health["db_connected"] is False
    assert "down" in health["db_error"]


def test_warm_up_skipped_without_db(no_db, monkeypatch):
    monkeypatch.setattr(dl, "_warmup_started", False)
    assert dl.warm_up() is False
    assert dl._warmup_started is False


def test_warm_up_runs_once(monkeypatch):
    monkeypatch.setattr(dl, "database_configured", lambda: True)
    monkeypatch.setattr(dl, "_warmup_started", False)
    started = []
    monkeypatch.setattr(dl.threading, "Thread",
                        lambda **kw: MagicMock(start=lambda: started.append(kw["name"])))
    assert dl.warm_up() is True
    assert dl.warm_up() is False
    assert started == ["neon-warmup"]


def test_upsert_ext_prices_skips_empty_and_none(monkeypatch):
    monkeypatch.setattr(dl, "database_configured", lambda: True)
    with patch("engine.database.repository.get_engine") as get_engine:
        dl.upsert_ext_prices({})
        dl.upsert_ext_prices({"vix": None})
    get_engine.assert_not_called()


def test_upsert_ext_prices_skips_without_db(no_db):
    with patch("engine.database.repository.get_engine") as get_engine:
        dl.upsert_ext_prices({"vix": 14.2})
    get_engine.assert_not_called()


def test_upsert_ext_prices_writes_rows(monkeypatch):
    monkeypatch.setattr(dl, "database_configured", lambda: True)
    conn = MagicMock()
    engine = MagicMock()
    engine.begin.return_value.__enter__.return_value = conn
    with patch("engine.database.repository.get_engine", return_value=engine):
        dl.upsert_ext_prices({"vix": 14.2, "us2y": None, "us10y": 4.1})
    rows = conn.execute.call_args.args[1]
    assert {r["asset"] for r in rows} == {"vix", "us10y"}
    assert all(r["src"] == "yahoo_finance" for r in rows)
