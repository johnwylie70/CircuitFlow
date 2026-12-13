"""The database node, for engines beyond sqlite.

The writer emits inline stdlib `sqlite3` for sqlite backends — plain
Python, as a Python dev would write it. For anything else (postgres,
mysql, …) there is no stdlib idiom, so the node function is this module:
`pip install circuitflow[db]` (SQLAlchemy) and the engine runs there.
SQLite also works here, stdlib-only, when SQLAlchemy is absent.

    rows = database.query("SELECT ... WHERE id = ?", (ticket_id,),
                          engine="postgres", dsn="postgresql+psycopg://…")
    database.execute("INSERT INTO t VALUES (?)", (value,), file="app.db")

Rows come back as dicts (the canvas database output's `rows` value);
`execute` returns ``{"rowcount": n}``. SQL is always parameterized —
placeholders follow the engine (? for sqlite, :name for SQLAlchemy).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Union

from .debuglog import get_logger
from .models.base import CircuitFlowError

_log = get_logger("database")


def _sqlite_query(sql: str, params: Sequence[Any], file: Optional[str]) -> List[Dict[str, Any]]:
    conn = sqlite3.connect(file or ":memory:")
    try:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute(sql, list(params)).fetchall()]
    finally:
        conn.close()


def _sqlite_execute(sql: str, params: Sequence[Any], file: Optional[str]) -> Dict[str, Any]:
    conn = sqlite3.connect(file or ":memory:")
    try:
        cur = conn.execute(sql, list(params))
        conn.commit()
        return {"rowcount": cur.rowcount}
    finally:
        conn.close()


def _sqlalchemy():
    try:
        import sqlalchemy
    except ImportError:
        raise CircuitFlowError(
            "non-sqlite database engines need SQLAlchemy — pip install circuitflow[db]")
    return sqlalchemy


def _run(sql: str, params: Sequence[Any], engine: str, file: Optional[str],
         dsn: Optional[str], *, write: bool) -> Any:
    if engine.lower().startswith("sqlite") and not dsn:
        if write:
            return _sqlite_execute(sql, params, file)
        return _sqlite_query(sql, params, file)
    if not dsn:
        raise CircuitFlowError(
            "database engine %r needs a dsn= URL (e.g. "
            "\"postgresql+psycopg://user:pw@host/db\") — the canvas's "
            "connection settings have no standalone equivalent" % engine)
    sqlalchemy = _sqlalchemy()
    url = dsn
    if engine.lower().startswith("sqlite") and file:
        url = "sqlite:///%s" % Path(file)
    db = sqlalchemy.create_engine(url)
    try:
        with db.connect() as conn:
            params_dict = dict(enumerate(params))
            # SQLAlchemy text() uses :name placeholders; positional ? from
            # canvas SQL for sqlite-via-sqlalchemy is rewritten 1-based.
            if url.startswith("sqlite") and params:
                sql_text = sql
                for i in range(len(params), 0, -1):
                    sql_text = sql_text.replace("?", ":p%d" % i, 1)
                params_dict = {"p%d" % (i + 1): v for i, v in enumerate(params)}
            else:
                sql_text = sql
            result = conn.execute(sqlalchemy.text(sql_text), params_dict)
            if write:
                conn.commit()
                return {"rowcount": result.rowcount if result.rowcount is not None else -1}
            return [dict(r) for r in result.mappings().all()]
    finally:
        db.dispose()


def query(sql: str, params: Sequence[Any] = (), *, engine: str = "sqlite",
          file: Optional[str] = None, dsn: Optional[str] = None) -> List[Dict[str, Any]]:
    """Run a parameterized SELECT; return rows as dicts."""
    return _run(sql, params, engine, file, dsn, write=False)


def execute(sql: str, params: Sequence[Any] = (), *, engine: str = "sqlite",
            file: Optional[str] = None, dsn: Optional[str] = None) -> Dict[str, Any]:
    """Run a parameterized write; return ``{"rowcount": n}``."""
    return _run(sql, params, engine, file, dsn, write=True)


__all__ = ["query", "execute"]
