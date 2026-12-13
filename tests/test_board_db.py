"""Board storage backends: SQLite WAL, and Postgres when a test DB is given.

The live Postgres contract runs only when CIRCUITFLOW_TEST_POSTGRES_URL
points at a throwaway database (it drops its own two tables). Everything
else here is construction-level: env resolution, the missing-extra error,
and the factory's board="postgres" wiring against a stub psycopg.
"""
from __future__ import annotations

import os
import sys
import types

import pytest

from circuitflow.board import PostgresBoard, SqliteBoard, create_ticket, move_ticket


def _ticket(tid="T1", **extra):
    base = {"id": tid, "title": "Ticket %s" % tid, "status": "Ready", "labels": ["factory-ready"]}
    base.update(extra)
    return base


def test_sqlite_board_uses_wal(tmp_path):
    board = SqliteBoard(tmp_path / "b.sqlite3")
    mode = board._conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert mode == "wal"
    board.close()


class _FakeCursor:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.sql = sql

    def fetchone(self):
        return None

    def fetchall(self):
        return []


class _FakeConn:
    def __init__(self, url):
        self.url = url

    def cursor(self):
        return _FakeCursor()

    def close(self):
        pass


@pytest.fixture()
def fake_psycopg(monkeypatch):
    calls = []
    module = types.SimpleNamespace(
        connect=lambda url, autocommit=False: calls.append(url) or _FakeConn(url))
    monkeypatch.setitem(sys.modules, "psycopg", module)
    return calls


def test_postgres_board_env_resolution_and_factory_wiring(fake_psycopg, monkeypatch, tmp_path):
    from circuitflow import factory

    monkeypatch.setenv("CIRCUITFLOW_BOARD_DATABASE_URL", "postgresql://env-db/board")
    board = PostgresBoard()
    assert board.url == "postgresql://env-db/board"

    monkeypatch.delenv("CIRCUITFLOW_BOARD_DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://conventional-db/board")
    assert PostgresBoard().url == "postgresql://conventional-db/board"

    monkeypatch.setenv("CIRCUITFLOW_BOARD_DATABASE_URL", "postgresql://env-db/board")

    def build(work):
        return {"exit": "complete"}

    plant = factory(board="postgres", project=str(tmp_path),
                    queue={"status": "Ready", "label": "factory-ready"},
                    lanes=1, pipeline=[build])
    started = plant._start()
    assert isinstance(started, PostgresBoard)
    assert started.url == "postgresql://env-db/board"


def test_postgres_board_needs_a_url(monkeypatch):
    monkeypatch.delenv("CIRCUITFLOW_BOARD_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValueError, match="DATABASE_URL"):
        PostgresBoard()


def test_postgres_board_missing_extra_names_the_install(monkeypatch):
    monkeypatch.setitem(sys.modules, "psycopg", None)
    with pytest.raises(RuntimeError, match=r"circuitflow\[postgres\]"):
        PostgresBoard("postgresql://nowhere/db")


LIVE_URL = os.environ.get("CIRCUITFLOW_TEST_POSTGRES_URL")


@pytest.mark.skipif(not LIVE_URL, reason="no CIRCUITFLOW_TEST_POSTGRES_URL for the live Postgres contract")
def test_postgres_board_live_contract():
    import psycopg

    conn = psycopg.connect(LIVE_URL, autocommit=True)
    with conn.cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS circuitflow_tickets")
        cur.execute("DROP TABLE IF EXISTS circuitflow_reports")
    conn.close()

    board = PostgresBoard(LIVE_URL)
    try:
        create_ticket(board, _ticket("A"))
        create_ticket(board, _ticket("B"))
        create_ticket(board, _ticket("C"))
        assert [t["id"] for t in board.list("queued")] == ["A", "B", "C"]
        moved = move_ticket(board, "C", before_id="A")
        assert moved["order"] == 0
        assert [t["id"] for t in board.list("queued")] == ["C", "A", "B"]
        claimed = board.claim("B", lane=2)
        assert claimed["state"] == "in-flight" and claimed["lane"] == 2
        assert board.get("B")["state"] == "in-flight"
        with pytest.raises(KeyError):
            board.claim("ZZ", lane=1)
        board.report({"pass_id": "p1", "tickets": {"A": "done"}})
        assert board.reports()[0]["pass_id"] == "p1"
        board.delete("A")
        assert board.get("A") is None
    finally:
        board.close()
        conn = psycopg.connect(LIVE_URL, autocommit=True)
        with conn.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS circuitflow_tickets")
            cur.execute("DROP TABLE IF EXISTS circuitflow_reports")
        conn.close()
