"""The local MLOps ledger: model versions, promotions, eval history and pricing.

The default is zero setup: standard-library SQLite in `.cogerra/state.db`
(override with `COGERRA_STATE_DB`; disable with `COGERRA_STATE=off`).
The database is a disposable index over the portable files in the repo and
`.cogerra/finetune/` bundles — delete it and rebuild from those artifacts.

Every default sits behind a small seam:

- `StateStore` protocol: implement or pass `configure_state(store=my_store)`
  to use Postgres, an HTTP registry or your own platform.
- `register_price_source(fn)`: dynamic pricing from your billing system.
- `register_hook(event, fn)`: observe `eval`, `model.registered`,
  `model.promoted` and `model.rolled_back` (for MLflow/W&B/CI sync).

Nothing in here may break a flow: recording failures warn and continue.
"""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
import os
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Protocol, Sequence, Tuple

from .debuglog import get_logger

_log = get_logger("state")

DEFAULT_DB = ".cogerra/state.db"
SCHEMA_VERSION = "1"
_DEFAULT_PRICE_FILE = Path(__file__).resolve().parent / "assets" / "model_prices.json"


class StateError(RuntimeError):
    """A model/state operation could not be completed."""


# ── Normalisation helpers ────────────────────────────────────────────────────


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dump(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def _load(text: Optional[str], default: Any = None) -> Any:
    if text is None:
        return default
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def normalise_usage(usage: Any) -> Optional[Dict[str, int]]:
    """Canonical usage counters from a Usage object or a mapping."""
    if usage is None:
        return None
    if isinstance(usage, Mapping):
        raw = dict(usage)
    elif hasattr(usage, "__dict__"):
        raw = dict(vars(usage))
    elif isinstance(usage, (int, float)):
        raw = {"total_tokens": int(usage)}
    else:
        return None

    def pick(*keys: str) -> int:
        for key in keys:
            if raw.get(key) is not None:
                try:
                    return int(raw.get(key) or 0)
                except (TypeError, ValueError):
                    pass
        return 0

    prompt = pick("input_tokens", "prompt_tokens", "input", "prompt")
    completion = pick("output_tokens", "completion_tokens", "output", "completion")
    total = pick("total_tokens", "total")
    cache_read = pick("cache_read_tokens", "cached_input_tokens")
    cache_write = pick("cache_write_tokens", "cache_creation_input_tokens")
    if not total:
        total = prompt + completion
    if not prompt and not completion and not total and not cache_read and not cache_write:
        return None
    out = {
        "input_tokens": prompt,
        "output_tokens": completion,
        "total_tokens": total,
    }
    if cache_read:
        out["cache_read_tokens"] = cache_read
    if cache_write:
        out["cache_write_tokens"] = cache_write
    return out


def _usage_dict_for_report(usage: Mapping[str, int]) -> Dict[str, int]:
    return {
        "input_tokens": int(usage.get("input_tokens") or 0),
        "output_tokens": int(usage.get("output_tokens") or 0),
        "total_tokens": int(usage.get("total_tokens") or usage.get("input_tokens", 0) + usage.get("output_tokens", 0)),
    }


# ── Bundled default prices ───────────────────────────────────────────────────


def _bundled_prices() -> Dict[str, Any]:
    try:
        return json.loads(_DEFAULT_PRICE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"currency": "USD", "unit": 1_000_000, "effective_date": "", "source": "bundled", "prices": {}}


def _normalise_price(row: Mapping[str, Any], *, model: str = "") -> Dict[str, Any]:
    """One price row in canonical shape (rates per `unit` tokens)."""
    return {
        "model": str(row.get("model") or model),
        "input": float(row.get("input") or 0.0),
        "output": float(row.get("output") or 0.0),
        "cache_read": float(row.get("cache_read") or 0.0),
        "cache_write": float(row.get("cache_write") or 0.0),
        "currency": str(row.get("currency") or "USD"),
        "unit": int(row.get("unit") or 1_000_000),
        "source": str(row.get("source") or "user"),
        "effective_date": str(row.get("effective_date") or ""),
    }


def _seed_price_rows() -> List[Dict[str, Any]]:
    seeded = _bundled_prices()
    common = {
        "currency": seeded.get("currency", "USD"),
        "unit": seeded.get("unit", 1_000_000),
        "source": seeded.get("source", "bundled"),
        "effective_date": seeded.get("effective_date", ""),
    }
    rows: List[Dict[str, Any]] = []
    for model, spec in (seeded.get("prices") or {}).items():
        if not isinstance(spec, Mapping):
            continue
        row = dict(common)
        row["model"] = str(model)
        row.update(spec)
        rows.append(_normalise_price(row, model=str(model)))
    return rows


# ── Store protocol and implementations ───────────────────────────────────────


class StateStore(Protocol):
    """The persistence seam; SQLite is the zero-setup default."""

    def register_model(
        self, name: str, *, content_hash: str, bundle_path: Optional[str] = None,
        manifest_path: Optional[str] = None, entry: Optional[Mapping[str, Any]] = None,
        scorecard: Optional[Mapping[str, Any]] = None,
        lineage: Optional[Mapping[str, Any]] = None,
        metadata: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]: ...

    def get_model(self, name: str, version: Optional[int] = None,
                  alias: Optional[str] = None) -> Optional[Dict[str, Any]]: ...

    def list_models(self, name: Optional[str] = None) -> List[Dict[str, Any]]: ...

    def list_versions(self, name: str) -> List[Dict[str, Any]]: ...

    def promote(self, name: str, version: Optional[int] = None, *,
                alias: str = "prod", by: Optional[str] = None,
                note: str = "") -> Dict[str, Any]: ...

    def rollback(self, name: str, *, alias: str = "prod", by: Optional[str] = None,
                 note: str = "") -> Dict[str, Any]: ...

    def history(self, name: str, alias: Optional[str] = None) -> List[Dict[str, Any]]: ...

    def record_eval(self, entry: Mapping[str, Any]) -> Dict[str, Any]: ...
    def list_evals(self, limit: int = 20, name: Optional[str] = None) -> List[Dict[str, Any]]: ...
    def get_eval(self, eval_id: str) -> Optional[Dict[str, Any]]: ...
    def previous_eval(self, name: str, *, exclude_id: Optional[str] = None) -> Optional[Dict[str, Any]]: ...
    def eval_report_json(self, eval_id: str) -> Optional[str]: ...

    def set_price(self, model: str, input: float, output: float, *,
                  cache_read: float = 0.0, cache_write: float = 0.0,
                  currency: str = "USD", unit: int = 1_000_000,
                  source: str = "user", effective_date: str = "") -> Dict[str, Any]: ...

    def get_price(self, model: str) -> Optional[Dict[str, Any]]: ...
    def list_prices(self) -> List[Dict[str, Any]]: ...
    def close(self) -> None: ...


def _model_record(row: Any, aliases: Optional[Mapping[str, int]] = None) -> Dict[str, Any]:
    return {
        "name": row["name"],
        "version": int(row["version"]),
        "hash": row["hash"],
        "bundle_path": row["bundle_path"],
        "manifest_path": row["manifest_path"],
        "entry": _load(row["entry_json"], {}) or {},
        "scorecard": _load(row["scorecard_json"]),
        "lineage": _load(row["lineage_json"]),
        "metadata": _load(row["metadata_json"], {}) or {},
        "created_at": row["created_at"],
        "aliases": dict(aliases or {}),
    }


def _eval_record(row: Any) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "passed": int(row["passed"]),
        "total": int(row["total"]),
        "failed": int(row["failed"]),
        "errors": int(row["errors"]),
        "pass_rate": float(row["pass_rate"] or 0.0),
        "mean_score": row["mean_score"],
        "duration_ms": row["duration_ms"],
        "total_cost": row["total_cost"],
        "usage": _load(row["usage_json"], {}) or {},
        "model_version": row["model_version"],
        "baseline_id": row["baseline_id"],
        "baseline_delta": row["baseline_delta"],
        "metadata": _load(row["metadata_json"], {}) or {},
        "created_at": row["created_at"],
    }


def _price_row(row: Any) -> Dict[str, Any]:
    return _normalise_price({
        "model": row["model"],
        "input": row["input"],
        "output": row["output"],
        "cache_read": row["cache_read"],
        "cache_write": row["cache_write"],
        "currency": row["currency"],
        "unit": row["unit"],
        "source": row["source"],
        "effective_date": row["effective_date"],
    })


_SCHEMA = """
CREATE TABLE IF NOT EXISTS state_meta (
  key TEXT PRIMARY KEY,
  value TEXT
);
CREATE TABLE IF NOT EXISTS model_versions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  version INTEGER NOT NULL,
  hash TEXT NOT NULL,
  bundle_path TEXT,
  manifest_path TEXT,
  entry_json TEXT,
  scorecard_json TEXT,
  lineage_json TEXT,
  metadata_json TEXT,
  created_at TEXT NOT NULL,
  UNIQUE(name, version)
);
CREATE UNIQUE INDEX IF NOT EXISTS model_versions_content
  ON model_versions(name, hash);
CREATE TABLE IF NOT EXISTS model_aliases (
  name TEXT NOT NULL,
  alias TEXT NOT NULL,
  version INTEGER NOT NULL,
  previous_version INTEGER,
  updated_at TEXT NOT NULL,
  by TEXT,
  note TEXT,
  PRIMARY KEY(name, alias)
);
CREATE TABLE IF NOT EXISTS model_promotions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  version INTEGER NOT NULL,
  alias TEXT NOT NULL,
  action TEXT NOT NULL,
  previous_version INTEGER,
  by TEXT,
  note TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS model_prices (
  model TEXT PRIMARY KEY COLLATE NOCASE,
  input REAL NOT NULL DEFAULT 0,
  output REAL NOT NULL DEFAULT 0,
  cache_read REAL NOT NULL DEFAULT 0,
  cache_write REAL NOT NULL DEFAULT 0,
  currency TEXT NOT NULL DEFAULT 'USD',
  unit INTEGER NOT NULL DEFAULT 1000000,
  source TEXT,
  effective_date TEXT,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS eval_runs (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  passed INTEGER NOT NULL,
  total INTEGER NOT NULL,
  failed INTEGER NOT NULL,
  errors INTEGER NOT NULL,
  pass_rate REAL NOT NULL,
  mean_score REAL,
  duration_ms REAL,
  total_cost REAL,
  usage_json TEXT,
  model_version TEXT,
  baseline_id TEXT,
  baseline_delta REAL,
  metadata_json TEXT,
  report_json TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS eval_runs_name ON eval_runs(name, created_at);
"""


class SqliteStateStore:
    """SQLite ledger — the zero-setup default (`.cogerra/state.db`)."""

    def __init__(self, path: Any = DEFAULT_DB) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False, timeout=10.0)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            try:
                if self.path != ":memory:":
                    self._conn.execute("PRAGMA busy_timeout = 10000")
                    self._conn.execute("PRAGMA journal_mode = WAL")
            except sqlite3.DatabaseError:
                pass
            self._conn.executescript(_SCHEMA)
            self._conn.execute(
                "INSERT OR IGNORE INTO state_meta(key, value) VALUES('schema_version', ?)",
                (SCHEMA_VERSION,),
            )
            count = self._conn.execute("SELECT COUNT(*) FROM model_prices").fetchone()[0]
            if not count:
                for row in _seed_price_rows():
                    self._insert_price(row)
            self._conn.commit()

    def _insert_price(self, row: Mapping[str, Any]) -> None:
        price = _normalise_price(row)
        self._conn.execute(
            """INSERT OR REPLACE INTO model_prices
               (model, input, output, cache_read, cache_write, currency, unit,
                source, effective_date, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (price["model"], price["input"], price["output"], price["cache_read"],
             price["cache_write"], price["currency"], price["unit"], price["source"],
             price["effective_date"], _now()),
        )

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    # ── models ──
    def register_model(self, name: str, *, content_hash: str,
                       bundle_path: Optional[str] = None,
                       manifest_path: Optional[str] = None,
                       entry: Optional[Mapping[str, Any]] = None,
                       scorecard: Optional[Mapping[str, Any]] = None,
                       lineage: Optional[Mapping[str, Any]] = None,
                       metadata: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM model_versions WHERE name = ? AND hash = ?",
                (name, content_hash),
            ).fetchone()
            if existing is not None:
                # Refresh the payload (a package may add a scorecard later).
                self._conn.execute(
                    """UPDATE model_versions
                       SET bundle_path = COALESCE(?, bundle_path),
                           manifest_path = COALESCE(?, manifest_path),
                           entry_json = COALESCE(?, entry_json),
                           scorecard_json = COALESCE(?, scorecard_json),
                           lineage_json = COALESCE(?, lineage_json),
                           metadata_json = COALESCE(?, metadata_json)
                       WHERE id = ?""",
                    (bundle_path, manifest_path,
                     _dump(dict(entry)) if entry is not None else None,
                     _dump(dict(scorecard)) if scorecard is not None else None,
                     _dump(dict(lineage)) if lineage is not None else None,
                     _dump(dict(metadata)) if metadata is not None else None,
                     existing["id"]),
                )
                self._conn.commit()
                row = self._conn.execute("SELECT * FROM model_versions WHERE id = ?", (existing["id"],)).fetchone()
                record = _model_record(row, self._aliases(name))
                record["created"] = False
                return record
            row_max = self._conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS v FROM model_versions WHERE name = ?", (name,)
            ).fetchone()
            version = int(row_max["v"]) + 1
            self._conn.execute(
                """INSERT INTO model_versions
                   (name, version, hash, bundle_path, manifest_path, entry_json,
                    scorecard_json, lineage_json, metadata_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (name, version, content_hash, bundle_path, manifest_path,
                 _dump(dict(entry)) if entry is not None else None,
                 _dump(dict(scorecard)) if scorecard is not None else None,
                 _dump(dict(lineage)) if lineage is not None else None,
                 _dump(dict(metadata)) if metadata is not None else None,
                 _now()),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM model_versions WHERE name = ? AND version = ?", (name, version)
            ).fetchone()
            record = _model_record(row, self._aliases(name))
            record["created"] = True
            return record

    def _aliases(self, name: str) -> Dict[str, int]:
        rows = self._conn.execute(
            "SELECT alias, version FROM model_aliases WHERE name = ?", (name,)
        ).fetchall()
        return {row["alias"]: int(row["version"]) for row in rows}

    def _get_version(self, name: str, version: int) -> Optional[Dict[str, Any]]:
        row = self._conn.execute(
            "SELECT * FROM model_versions WHERE name = ? AND version = ?", (name, int(version))
        ).fetchone()
        return _model_record(row, self._aliases(name)) if row is not None else None

    def get_model(self, name: str, version: Optional[int] = None,
                  alias: Optional[str] = None) -> Optional[Dict[str, Any]]:
        with self._lock:
            if version is None and alias:
                row = self._conn.execute(
                    "SELECT version FROM model_aliases WHERE name = ? AND alias = ?",
                    (name, alias),
                ).fetchone()
                if row is None:
                    return None
                version = int(row["version"])
            if version is None:
                row = self._conn.execute(
                    "SELECT MAX(version) AS v FROM model_versions WHERE name = ?", (name,)
                ).fetchone()
                if row is None or row["v"] is None:
                    return None
                version = int(row["v"])
            rec = self._get_version(name, int(version))
            if rec is not None and alias:
                rec["resolved_alias"] = alias
            return rec

    def list_versions(self, name: str) -> List[Dict[str, Any]]:
        with self._lock:
            aliases = self._aliases(name)
            rows = self._conn.execute(
                "SELECT * FROM model_versions WHERE name = ? ORDER BY version DESC", (name,)
            ).fetchall()
            return [_model_record(row, aliases) for row in rows]

    def list_models(self, name: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            names = [name] if name else [
                row["name"] for row in self._conn.execute(
                    "SELECT DISTINCT name FROM model_versions ORDER BY name"
                ).fetchall()
            ]
            out = []
            for model_name in names:
                versions = self.list_versions(model_name)
                if not versions:
                    continue
                first = versions[0]
                out.append({
                    "name": model_name,
                    "latest": first["version"],
                    "versions": len(versions),
                    "aliases": first.get("aliases") or {},
                    "hash": first["hash"],
                    "created_at": first["created_at"],
                })
            return out

    def promote(self, name: str, version: Optional[int] = None, *,
                alias: str = "prod", by: Optional[str] = None,
                note: str = "") -> Dict[str, Any]:
        with self._lock:
            if version is None:
                latest = self.get_model(name)
                if latest is None:
                    raise StateError("no model named %r in the ledger" % name)
                version = latest["version"]
            rec = self._get_version(name, int(version))
            if rec is None:
                raise StateError("model %r has no version %s" % (name, version))
            prev_row = self._conn.execute(
                "SELECT version FROM model_aliases WHERE name = ? AND alias = ?",
                (name, alias),
            ).fetchone()
            previous = int(prev_row["version"]) if prev_row is not None else None
            now = _now()
            self._conn.execute(
                """INSERT INTO model_aliases(name, alias, version, previous_version, updated_at, by, note)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(name, alias) DO UPDATE SET
                     version = excluded.version,
                     previous_version = excluded.previous_version,
                     updated_at = excluded.updated_at,
                     by = excluded.by,
                     note = excluded.note""",
                (name, alias, int(version), previous, now, by, note),
            )
            self._conn.execute(
                """INSERT INTO model_promotions
                   (name, version, alias, action, previous_version, by, note, created_at)
                   VALUES (?, ?, ?, 'promote', ?, ?, ?, ?)""",
                (name, int(version), alias, previous, by, note, now),
            )
            self._conn.commit()
            rec["aliases"] = self._aliases(name)
            rec["alias"] = alias
            rec["previous_version"] = previous
            rec["promoted_by"] = by
            rec["promoted_at"] = now
            return rec

    def rollback(self, name: str, *, alias: str = "prod", by: Optional[str] = None,
                 note: str = "") -> Dict[str, Any]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM model_aliases WHERE name = ? AND alias = ?",
                (name, alias),
            ).fetchone()
            if row is None:
                raise StateError("model %r has no %r alias to roll back" % (name, alias))
            current = int(row["version"])
            previous = row["previous_version"]
            if previous is None:
                # Fall back to the last different promoted version in history.
                history_row = self._conn.execute(
                    """SELECT version FROM model_promotions
                       WHERE name = ? AND alias = ? AND action = 'promote' AND version != ?
                       ORDER BY id DESC LIMIT 1""",
                    (name, alias, current),
                ).fetchone()
                previous = int(history_row["version"]) if history_row is not None else None
            if previous is None:
                raise StateError("model %r has no previous version for %r to roll back to" % (name, alias))
            previous = int(previous)
            target = self._get_version(name, previous)
            if target is None:
                raise StateError("model %r version %s no longer exists" % (name, previous))
            # Remember the version before the target that we are rolling back to.
            prior_row = self._conn.execute(
                """SELECT previous_version FROM model_promotions
                   WHERE name = ? AND alias = ? AND version = ? AND action = 'promote'
                   ORDER BY id DESC LIMIT 1""",
                (name, alias, previous),
            ).fetchone()
            prior_previous = prior_row["previous_version"] if prior_row is not None else None
            now = _now()
            self._conn.execute(
                """UPDATE model_aliases
                   SET version = ?, previous_version = ?, updated_at = ?, by = ?, note = ?
                   WHERE name = ? AND alias = ?""",
                (previous, prior_previous, now, by, note, name, alias),
            )
            self._conn.execute(
                """INSERT INTO model_promotions
                   (name, version, alias, action, previous_version, by, note, created_at)
                   VALUES (?, ?, ?, 'rollback', ?, ?, ?, ?)""",
                (name, previous, alias, current, by, note, now),
            )
            self._conn.commit()
            target["aliases"] = self._aliases(name)
            target["alias"] = alias
            target["previous_version"] = current
            target["rolled_back_by"] = by
            target["rolled_back_at"] = now
            return target

    def history(self, name: str, alias: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            if alias:
                rows = self._conn.execute(
                    "SELECT * FROM model_promotions WHERE name = ? AND alias = ? ORDER BY id DESC",
                    (name, alias),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM model_promotions WHERE name = ? ORDER BY id DESC",
                    (name,),
                ).fetchall()
            return [{
                "id": int(row["id"]), "name": row["name"], "version": int(row["version"]),
                "alias": row["alias"], "action": row["action"],
                "previous_version": row["previous_version"], "by": row["by"],
                "note": row["note"], "created_at": row["created_at"],
            } for row in rows]

    # ── evals ──
    def record_eval(self, entry: Mapping[str, Any]) -> Dict[str, Any]:
        with self._lock:
            self._conn.execute(
                """INSERT INTO eval_runs
                   (id, name, passed, total, failed, errors, pass_rate, mean_score,
                    duration_ms, total_cost, usage_json, model_version, baseline_id,
                    baseline_delta, metadata_json, report_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (entry["id"], entry["name"], int(entry["passed"]), int(entry["total"]),
                 int(entry["failed"]), int(entry["errors"]), float(entry["pass_rate"]),
                 entry.get("mean_score"), entry.get("duration_ms"), entry.get("total_cost"),
                 _dump(entry.get("usage") or {}), entry.get("model_version"),
                 entry.get("baseline_id"), entry.get("baseline_delta"),
                 _dump(entry.get("metadata") or {}), entry.get("report_json"),
                 entry.get("created_at") or _now()),
            )
            self._conn.commit()
            return dict(entry)

    def _eval_row(self, row: Any) -> Dict[str, Any]:
        return {
            "id": row["id"], "name": row["name"], "passed": int(row["passed"]),
            "total": int(row["total"]), "failed": int(row["failed"]),
            "errors": int(row["errors"]), "pass_rate": float(row["pass_rate"] or 0.0),
            "mean_score": row["mean_score"], "duration_ms": row["duration_ms"],
            "total_cost": row["total_cost"], "usage": _load(row["usage_json"], {}) or {},
            "model_version": row["model_version"], "baseline_id": row["baseline_id"],
            "baseline_delta": row["baseline_delta"],
            "metadata": _load(row["metadata_json"], {}) or {},
            "created_at": row["created_at"],
        }

    def previous_eval(self, name: str, *, exclude_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM eval_runs WHERE name = ? AND id != ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (name, exclude_id or ""),
            ).fetchone()
            return self._eval_row(row) if row is not None else None

    def eval_report_json(self, eval_id: str) -> Optional[str]:
        with self._lock:
            row = self._conn.execute(
                "SELECT report_json FROM eval_runs WHERE id = ?", (eval_id,)
            ).fetchone()
            return row["report_json"] if row is not None else None

    def list_evals(self, limit: int = 20, name: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            if name:
                rows = self._conn.execute(
                    "SELECT * FROM eval_runs WHERE name = ? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                    (name, int(limit)),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM eval_runs ORDER BY created_at DESC, rowid DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            return [self._eval_row(row) for row in rows]

    def get_eval(self, eval_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM eval_runs WHERE id = ?", (eval_id,)
            ).fetchone()
            return self._eval_row(row) if row is not None else None

    # ── pricing ──
    def set_price(self, model: str, input: float, output: float, *,
                  cache_read: float = 0.0, cache_write: float = 0.0,
                  currency: str = "USD", unit: int = 1_000_000,
                  source: str = "user", effective_date: str = "") -> Dict[str, Any]:
        price = _normalise_price({
            "model": model, "input": input, "output": output,
            "cache_read": cache_read, "cache_write": cache_write,
            "currency": currency, "unit": unit, "source": source,
            "effective_date": effective_date,
        })
        with self._lock:
            self._insert_price(price)
            self._conn.commit()
        return price

    def get_price(self, model: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM model_prices WHERE model = ? COLLATE NOCASE", (str(model),)
            ).fetchone()
            return _price_row(row) if row is not None else None

    def list_prices(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM model_prices ORDER BY model").fetchall()
            return [_price_row(row) for row in rows]


class MemoryStateStore:
    """In-process store for tests and embedding (no file, no setup)."""

    def __init__(self, *, seed_prices: bool = True) -> None:
        self._lock = threading.RLock()
        self._models: List[Dict[str, Any]] = []
        self._aliases: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self._promotions: List[Dict[str, Any]] = []
        self._evals: List[Dict[str, Any]] = []
        self._prices: Dict[str, Dict[str, Any]] = {}
        self._next_id = 1
        if seed_prices:
            for row in _seed_price_rows():
                self._prices[row["model"].lower()] = dict(row)

    def close(self) -> None:
        pass

    def register_model(self, name: str, *, content_hash: str,
                       bundle_path: Optional[str] = None,
                       manifest_path: Optional[str] = None,
                       entry: Optional[Mapping[str, Any]] = None,
                       scorecard: Optional[Mapping[str, Any]] = None,
                       lineage: Optional[Mapping[str, Any]] = None,
                       metadata: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
        with self._lock:
            for rec in self._models:
                if rec["name"] == name and rec["hash"] == content_hash:
                    if bundle_path is not None:
                        rec["bundle_path"] = bundle_path
                    if manifest_path is not None:
                        rec["manifest_path"] = manifest_path
                    if entry is not None:
                        rec["entry"] = dict(entry)
                    if scorecard is not None:
                        rec["scorecard"] = dict(scorecard)
                    if lineage is not None:
                        rec["lineage"] = dict(lineage)
                    if metadata is not None:
                        rec["metadata"] = dict(metadata)
                    out = dict(rec, aliases=self._aliases_for(name), created=False)
                    return out
            version = max([r["version"] for r in self._models if r["name"] == name] or [0]) + 1
            rec = {
                "name": name, "version": version, "hash": content_hash,
                "bundle_path": bundle_path, "manifest_path": manifest_path,
                "entry": dict(entry or {}), "scorecard": dict(scorecard) if scorecard is not None else None,
                "lineage": dict(lineage) if lineage is not None else None,
                "metadata": dict(metadata or {}), "created_at": _now(),
            }
            self._models.append(rec)
            return dict(rec, aliases=self._aliases_for(name), created=True)

    def _aliases_for(self, name: str) -> Dict[str, int]:
        return {alias: int(rec["version"]) for (model, alias), rec in self._aliases.items() if model == name}

    def _find_version(self, name: str, version: int) -> Optional[Dict[str, Any]]:
        for rec in self._models:
            if rec["name"] == name and rec["version"] == version:
                return dict(rec, aliases=self._aliases_for(name))
        return None

    def get_model(self, name: str, version: Optional[int] = None,
                  alias: Optional[str] = None) -> Optional[Dict[str, Any]]:
        with self._lock:
            if version is None and alias:
                info = self._aliases.get((name, alias))
                if info is None:
                    return None
                version = int(info["version"])
            if version is None:
                versions = [r["version"] for r in self._models if r["name"] == name]
                if not versions:
                    return None
                version = max(versions)
            rec = self._find_version(name, int(version))
            if rec is not None and alias:
                rec["resolved_alias"] = alias
            return rec

    def list_versions(self, name: str) -> List[Dict[str, Any]]:
        with self._lock:
            return sorted(
                [dict(r, aliases=self._aliases_for(name)) for r in self._models if r["name"] == name],
                key=lambda r: r["version"], reverse=True,
            )

    def list_models(self, name: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            names = [name] if name else sorted({r["name"] for r in self._models})
            out = []
            for model_name in names:
                versions = self.list_versions(model_name)
                if not versions:
                    continue
                out.append({
                    "name": model_name, "latest": versions[0]["version"],
                    "versions": len(versions), "aliases": versions[0]["aliases"],
                    "hash": versions[0]["hash"], "created_at": versions[0]["created_at"],
                })
            return out

    def promote(self, name: str, version: Optional[int] = None, *,
                alias: str = "prod", by: Optional[str] = None,
                note: str = "") -> Dict[str, Any]:
        with self._lock:
            if version is None:
                latest = self.get_model(name)
                if latest is None:
                    raise StateError("no model named %r in the ledger" % name)
                version = latest["version"]
            rec = self._find_version(name, int(version))
            if rec is None:
                raise StateError("model %r has no version %s" % (name, version))
            prev = self._aliases.get((name, alias))
            previous = int(prev["version"]) if prev else None
            now = _now()
            self._aliases[(name, alias)] = {
                "version": int(version), "previous_version": previous,
                "updated_at": now, "by": by, "note": note,
            }
            self._promotions.append({
                "id": self._next_id, "name": name, "version": int(version),
                "alias": alias, "action": "promote", "previous_version": previous,
                "by": by, "note": note, "created_at": now,
            })
            self._next_id += 1
            return dict(rec, aliases=self._aliases_for(name), alias=alias,
                        previous_version=previous, promoted_by=by, promoted_at=now)

    def rollback(self, name: str, *, alias: str = "prod", by: Optional[str] = None,
                 note: str = "") -> Dict[str, Any]:
        with self._lock:
            info = self._aliases.get((name, alias))
            if info is None:
                raise StateError("model %r has no %r alias to roll back" % (name, alias))
            current = int(info["version"])
            previous = info.get("previous_version")
            if previous is None:
                for row in reversed(self._promotions):
                    if row["name"] == name and row["alias"] == alias and row["action"] == "promote" and row["version"] != current:
                        previous = row["version"]
                        break
            if previous is None:
                raise StateError("model %r has no previous version for %r to roll back to" % (name, alias))
            target = self._find_version(name, int(previous))
            if target is None:
                raise StateError("model %r version %s no longer exists" % (name, previous))
            prior_previous = None
            for row in reversed(self._promotions):
                if row["name"] == name and row["alias"] == alias and row["action"] == "promote" and row["version"] == int(previous):
                    prior_previous = row["previous_version"]
                    break
            now = _now()
            self._aliases[(name, alias)] = {
                "version": int(previous), "previous_version": prior_previous,
                "updated_at": now, "by": by, "note": note,
            }
            self._promotions.append({
                "id": self._next_id, "name": name, "version": int(previous),
                "alias": alias, "action": "rollback", "previous_version": current,
                "by": by, "note": note, "created_at": now,
            })
            self._next_id += 1
            return dict(target, aliases=self._aliases_for(name), alias=alias,
                        previous_version=current, rolled_back_by=by, rolled_back_at=now)

    def history(self, name: str, alias: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            rows = [dict(r) for r in self._promotions if r["name"] == name and (not alias or r["alias"] == alias)]
            return sorted(rows, key=lambda r: r["id"], reverse=True)

    def record_eval(self, entry: Mapping[str, Any]) -> Dict[str, Any]:
        with self._lock:
            item = dict(entry)
            self._evals.append(item)
            return item

    def previous_eval(self, name: str, *, exclude_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        with self._lock:
            matches = [e for e in self._evals if e["name"] == name and e["id"] != (exclude_id or "")]
            return dict(matches[-1]) if matches else None

    def eval_report_json(self, eval_id: str) -> Optional[str]:
        with self._lock:
            for item in self._evals:
                if item["id"] == eval_id:
                    return item.get("report_json")
            return None

    def list_evals(self, limit: int = 20, name: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            rows = [e for e in self._evals if not name or e["name"] == name]
            return [dict(e) for e in reversed(rows[-int(limit):])]

    def get_eval(self, eval_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            for item in self._evals:
                if item["id"] == eval_id:
                    return dict(item)
            return None

    def set_price(self, model: str, input: float, output: float, *,
                  cache_read: float = 0.0, cache_write: float = 0.0,
                  currency: str = "USD", unit: int = 1_000_000,
                  source: str = "user", effective_date: str = "") -> Dict[str, Any]:
        price = _normalise_price({
            "model": model, "input": input, "output": output,
            "cache_read": cache_read, "cache_write": cache_write,
            "currency": currency, "unit": unit, "source": source,
            "effective_date": effective_date,
        })
        with self._lock:
            self._prices[model.lower()] = price
        return price

    def get_price(self, model: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            value = self._prices.get(str(model).lower())
            return dict(value) if value is not None else None

    def list_prices(self) -> List[Dict[str, Any]]:
        with self._lock:
            return sorted((dict(v) for v in self._prices.values()), key=lambda p: p["model"].lower())


# ── Process state, hooks and price sources ───────────────────────────────────

_configured_store: Optional[StateStore] = None
_enabled = True
_store_full_reports = False
_hooks: Dict[str, List[Callable[[Dict[str, Any]], Any]]] = {}
_price_sources: List[Callable[..., Any]] = []
_warned_missing_prices: set = set()


def state_db_path() -> str:
    return os.environ.get("COGERRA_STATE_DB") or DEFAULT_DB


def state_enabled() -> bool:
    if not _enabled:
        return False
    value = str(os.environ.get("COGERRA_STATE", "") or "").strip().lower()
    return value not in ("off", "0", "false", "no", "none", "disabled")


def configure_state(*, store: Optional[StateStore] = None, path: Any = None,
                    enabled: bool = True,
                    full_reports: Optional[bool] = None) -> None:
    """Install a custom store (`StateStore` protocol), a db path, or toggle recording.

    Eval runs store a compact outcome summary by default (case name, passed,
    score) so large datasets do not bloat the ledger. Pass
    ``full_reports=True`` (or set ``COGERRA_STATE_FULL_REPORTS=1``) to keep
    the complete per-case report in SQLite; otherwise write full reports with
    ``--output``/``report.save(...)``.
    """
    global _configured_store, _enabled, _store_full_reports
    if store is not None:
        _configured_store = store
        _enabled = True
    elif path is not None:
        _configured_store = SqliteStateStore(path)
        _enabled = True
    else:
        _enabled = bool(enabled)
    if full_reports is not None:
        _store_full_reports = bool(full_reports)


def reset_state() -> None:
    """Restore defaults (tests and embedders)."""
    global _configured_store, _enabled, _store_full_reports
    if _configured_store is not None:
        try:
            _configured_store.close()
        except Exception:
            pass
    _configured_store = None
    _enabled = True
    _store_full_reports = False
    _hooks.clear()
    _price_sources.clear()
    _warned_missing_prices.clear()


def _store(create: bool = True) -> Optional[StateStore]:
    if _configured_store is not None:
        return _configured_store
    if not state_enabled():
        return None
    path = state_db_path()
    if not create and path != ":memory:" and not Path(path).exists():
        return None
    try:
        return SqliteStateStore(path)
    except Exception as exc:  # a broken ledger must never break the flow
        _log.warning("state ledger unavailable at %s: %s", path, exc)
        return None


def register_hook(event: str, fn: Callable[[Dict[str, Any]], Any]) -> None:
    """Observe `eval`, `model.registered`, `model.promoted`, `model.rolled_back`."""
    _hooks.setdefault(str(event), []).append(fn)


def register_price_source(fn: Callable[..., Optional[Mapping[str, Any]]]) -> None:
    """Ask your billing system for a model's rates when the table has none."""
    _price_sources.append(fn)


def _fire(event: str, payload: Dict[str, Any]) -> None:
    for fn in list(_hooks.get(event, [])):
        try:
            fn(dict(payload))
        except Exception as exc:  # hooks are observers, not gatekeepers
            _log.warning("state hook %s failed: %s", event, exc)


# ── Module-level model registry API ──────────────────────────────────────────


def _model_content_hash(*, manifest_path: Optional[str] = None,
                        entry: Optional[Mapping[str, Any]] = None,
                        scorecard: Optional[Mapping[str, Any]] = None,
                        lineage: Optional[Mapping[str, Any]] = None) -> str:
    payload: Dict[str, Any] = {
        "entry": entry or {},
        "scorecard": scorecard or {},
        "lineage": lineage or {},
    }
    if manifest_path:
        try:
            payload["manifest"] = Path(str(manifest_path)).read_text(encoding="utf-8")
        except OSError:
            pass
    return hashlib.sha256(_dump(payload).encode("utf-8")).hexdigest()[:12]


def register_model(name: str, *, bundle_path: Any = None, manifest_path: Any = None,
                   entry: Optional[Mapping[str, Any]] = None,
                   scorecard: Optional[Mapping[str, Any]] = None,
                   lineage: Optional[Mapping[str, Any]] = None,
                   metadata: Optional[Mapping[str, Any]] = None,
                   content_hash: Optional[str] = None) -> Optional[Dict[str, Any]]:
    store = _store()
    if store is None:
        return None
    digest = content_hash or _model_content_hash(
        manifest_path=str(manifest_path) if manifest_path else None,
        entry=entry, scorecard=scorecard, lineage=lineage,
    )
    record = store.register_model(
        str(name), content_hash=digest,
        bundle_path=str(bundle_path) if bundle_path is not None else None,
        manifest_path=str(manifest_path) if manifest_path is not None else None,
        entry=dict(entry or {}), scorecard=dict(scorecard) if scorecard is not None else None,
        lineage=dict(lineage) if lineage is not None else None,
        metadata=dict(metadata or {}),
    )
    _fire("model.registered", record)
    return record


def parse_model_ref(ref: str) -> Tuple[str, Optional[str]]:
    """Split `name@alias` / `name@2`; no selector returns (name, None)."""
    text = str(ref)
    if "@" not in text:
        return text, None
    name, _, selector = text.rpartition("@")
    if not name:
        return text, None
    return name, selector or None


def resolve_model_ref(ref: str, *, create: bool = False) -> Optional[Dict[str, Any]]:
    name, selector = parse_model_ref(ref)
    store = _store(create=create)
    if store is None:
        return None
    if selector is None:
        rec = store.get_model(name)
    elif str(selector).isdigit():
        rec = store.get_model(name, version=int(selector))
    elif str(selector).lower() == "latest":
        rec = store.get_model(name)
    else:
        rec = store.get_model(name, alias=str(selector))
    if rec is not None:
        rec["ref"] = str(ref)
        rec["selector"] = selector
    return rec


def resolve_model_binding(ref: str) -> Optional[Dict[str, Any]]:
    """The binding entry for a versioned model ref, or None if not tracked."""
    rec = resolve_model_ref(ref)
    if rec is None:
        return None
    return dict(rec.get("entry") or {})


def promote_model(name: str, version: Optional[int] = None, *, alias: str = "prod",
                  by: Optional[str] = None, note: str = "") -> Optional[Dict[str, Any]]:
    store = _store()
    if store is None:
        return None
    record = store.promote(name, version, alias=alias, by=by, note=note)
    _fire("model.promoted", record)
    return record


def rollback_model(name: str, *, alias: str = "prod", by: Optional[str] = None,
                   note: str = "") -> Optional[Dict[str, Any]]:
    store = _store()
    if store is None:
        return None
    record = store.rollback(name, alias=alias, by=by, note=note)
    _fire("model.rolled_back", record)
    return record


# ── Pricing API ──────────────────────────────────────────────────────────────


def _config_price(config: Optional[Mapping[str, Any]], candidates: Sequence[str]) -> Optional[Dict[str, Any]]:
    if not isinstance(config, Mapping):
        return None
    pricing = config.get("pricing")
    if not isinstance(pricing, Mapping):
        return None
    lowered = {str(k).lower(): (k, v) for k, v in pricing.items()}
    for candidate in candidates:
        if not candidate:
            continue
        hit = pricing.get(candidate)
        if hit is None:
            entry = lowered.get(str(candidate).lower())
            hit = entry[1] if entry else None
        if isinstance(hit, Mapping):
            return _normalise_price(hit, model=str(candidate))
    return None


def price_for(model: str, *, binding: Optional[str] = None,
              config: Optional[Mapping[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Resolve a price row from CONFIG, the ledger, then registered sources."""
    candidates: List[str] = []
    for value in (model, binding):
        if not value:
            continue
        text = str(value)
        if text not in candidates:
            candidates.append(text)
        if "@" in text:
            base = text.rpartition("@")[0]
            if base and base not in candidates:
                candidates.append(base)
    from_config = _config_price(config, candidates)
    if from_config is not None:
        return from_config
    store = _store(create=False)
    if store is not None:
        for candidate in candidates:
            row = store.get_price(candidate)
            if row is not None:
                return row
    for source in list(_price_sources):
        for candidate in candidates:
            try:
                try:
                    hit = source(candidate, binding=binding)
                except TypeError:
                    hit = source(candidate)
            except Exception as exc:
                _log.warning("price source failed for %s: %s", candidate, exc)
                continue
            if isinstance(hit, Mapping):
                return _normalise_price(hit, model=candidate)
    return None


def cost_for(model: str, usage: Any, *, binding: Optional[str] = None,
             config: Optional[Mapping[str, Any]] = None) -> Optional[float]:
    """Cost of one usage sample in the price row's currency; None when unknown."""
    counts = normalise_usage(usage)
    if counts is None:
        return None
    price = price_for(model, binding=binding, config=config)
    if price is None:
        return None
    prompt = int(counts.get("input_tokens") or 0)
    completion = int(counts.get("output_tokens") or 0)
    total = int(counts.get("total_tokens") or 0)
    cache_read = int(counts.get("cache_read_tokens") or 0)
    cache_write = int(counts.get("cache_write_tokens") or 0)
    if not prompt and not completion and not cache_read and not cache_write:
        if total:
            return None  # no split: cannot price honestly
        return 0.0
    unit = float(price.get("unit") or 1_000_000)
    if not unit:
        return None
    value = (
        prompt * float(price.get("input") or 0.0)
        + completion * float(price.get("output") or 0.0)
        + cache_read * float(price.get("cache_read") or 0.0)
        + cache_write * float(price.get("cache_write") or 0.0)
    ) / unit
    return round(value, 10)


def set_price(model: str, input: float, output: float, **options: Any) -> Optional[Dict[str, Any]]:
    store = _store()
    if store is None:
        return None
    row = store.set_price(model, input, output, **options)
    _fire("price.updated", row)
    return row


# ── Usage metering for automatic eval cost/usage ─────────────────────────────


class UsageMeter:
    def __init__(self) -> None:
        self.input_tokens = 0
        self.output_tokens = 0
        self.total_tokens = 0
        self.cost = 0.0
        self.priced = False
        self.models: List[str] = []

    @property
    def usage(self) -> Optional[Dict[str, int]]:
        if not (self.input_tokens or self.output_tokens or self.total_tokens):
            return None
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
        }

    @property
    def total_cost(self) -> Optional[float]:
        return round(self.cost, 10) if self.priced else None

    def add(self, counts: Mapping[str, int], cost: Optional[float], model: str) -> None:
        self.input_tokens += int(counts.get("input_tokens") or 0)
        self.output_tokens += int(counts.get("output_tokens") or 0)
        self.total_tokens += int(counts.get("total_tokens") or 0)
        if cost is not None:
            self.cost += float(cost)
            self.priced = True
        if model:
            self.models.append(model)


_meter_var: contextvars.ContextVar[Optional[UsageMeter]] = contextvars.ContextVar(
    "cogerra_usage_meter", default=None
)
_suppress_eval_var: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "cogerra_suppress_eval", default=False
)


@contextlib.contextmanager
def suppress_eval_tracking() -> Iterator[None]:
    """Prevent nested helper calls (e.g. repeated evals) from recording runs."""
    token = _suppress_eval_var.set(True)
    try:
        yield
    finally:
        _suppress_eval_var.reset(token)


@contextlib.contextmanager
def measure() -> Iterator[UsageMeter]:
    """Collect model usage/cost inside the block (used by ``evalkit``)."""
    meter = UsageMeter()
    token = _meter_var.set(meter)
    try:
        yield meter
    finally:
        _meter_var.reset(token)


def record_usage(model: str, usage: Any, *, binding: Optional[str] = None,
                 config: Optional[Mapping[str, Any]] = None) -> Optional[float]:
    """Add one model reply's usage to the active meter, if any."""
    meter = _meter_var.get()
    if meter is None:
        return None
    counts = normalise_usage(usage)
    if counts is None:
        return None
    cost = cost_for(model, counts, binding=binding, config=config)
    if cost is None and not (counts.get("input_tokens") or counts.get("output_tokens")):
        cost = None
    if cost is None and price_for(model, binding=binding, config=config) is None:
        label = str(binding or model)
        if label not in _warned_missing_prices:
            _warned_missing_prices.add(label)
            _log.warning(
                "no price for model %r — cost is unknown; set CONFIG['pricing'] "
                "or `cogerra pricing set %s --input ... --output ...`",
                label, label,
            )
    meter.add(counts, cost, str(binding or model))
    return cost


# ── Eval auto-tracking ───────────────────────────────────────────────────────


def _eval_name(report: Any, fn: Optional[Callable[..., Any]] = None) -> str:
    metadata = getattr(report, "metadata", {}) or {}
    if metadata.get("name"):
        return str(metadata["name"])
    if fn is not None:
        module = getattr(fn, "__module__", "") or ""
        qualname = getattr(fn, "__qualname__", None) or getattr(fn, "__name__", "eval")
        return (module + ":" if module else "") + str(qualname)
    return "eval"


def _report_metadata_model(report: Any, fn: Optional[Callable[..., Any]]) -> Optional[str]:
    metadata = getattr(report, "metadata", {}) or {}
    if metadata.get("model"):
        return str(metadata["model"])
    if fn is not None:
        info = getattr(fn, "__cogerra_agent__", None)
        if isinstance(info, Mapping) and info.get("model"):
            return str(info["model"])
    return None


def _wants_full_reports() -> bool:
    if _store_full_reports:
        return True
    value = str(os.environ.get("COGERRA_STATE_FULL_REPORTS", "") or "").strip().lower()
    return value in ("1", "true", "yes", "on")


def _eval_report_payload(report: Any, metadata: Mapping[str, Any]) -> Dict[str, Any]:
    """The report blob kept in the ledger.

    Default: summary + compact per-case outcomes (name, passed, score) so
    exact fixed/regressed diffs still work without storing inputs, expected
    answers, actual outputs or judge tracebacks for every case. Full reports
    are opt-in (``full_reports=True`` / ``COGERRA_STATE_FULL_REPORTS=1``)
    or written to a file with ``--output`` / ``report.save(...)``.
    """
    if _wants_full_reports():
        payload = report.to_dict()
        payload["metadata"] = dict(metadata)
        return payload
    results = [
        {
            "name": str(getattr(item, "name", "")),
            "passed": bool(getattr(item, "passed", False)),
            "score": getattr(item, "score", None),
        }
        for item in getattr(report, "results", []) or []
    ]
    return {
        "total": int(getattr(report, "total", 0)),
        "passed": int(getattr(report, "passed", 0)),
        "pass_rate": float(getattr(report, "pass_rate", 0.0)),
        "mean_score": getattr(report, "mean_score", None),
        "duration_ms": getattr(report, "duration_ms", None),
        "total_cost": getattr(report, "total_cost", None),
        "usage": dict(getattr(report, "usage", {}) or {}),
        "metadata": dict(metadata),
        "results": results,
    }


def record_eval_report(report: Any, fn: Optional[Callable[..., Any]] = None) -> Optional[Dict[str, Any]]:
    """Record one eval report, compare with the previous same-named run."""
    if _suppress_eval_var.get():
        return None
    if not state_enabled() and _configured_store is None:
        return None
    store = _store()
    if store is None:
        return None
    try:
        name = _eval_name(report, fn)
        eval_id = "eval_" + uuid.uuid4().hex[:8]
        previous = None
        try:
            if hasattr(store, "previous_eval"):
                previous = store.previous_eval(name, exclude_id=eval_id)
            else:
                # Custom StateStore seam: the baseline falls back to list_evals.
                for item in store.list_evals(limit=10, name=name):
                    if item.get("id") != eval_id:
                        previous = item
                        break
        except Exception:
            previous = None
        baseline_id = None
        delta = None
        diff = None
        if previous is not None:
            baseline_id = previous.get("id")
            delta = round(float(getattr(report, "pass_rate", 0.0)) - float(previous.get("pass_rate", 0.0)), 6)
            prev_text = None
            try:
                if hasattr(store, "eval_report_json"):
                    prev_text = store.eval_report_json(baseline_id)
            except Exception:
                prev_text = None
            if prev_text:
                try:
                    from .evalkit import Report as _Report

                    diff = report.compare(_Report.from_dict(_load(prev_text, {}))).to_dict()
                except Exception:
                    diff = None
        metadata = dict(getattr(report, "metadata", {}) or {})
        model = _report_metadata_model(report, fn)
        if model:
            metadata.setdefault("model", model)
        metadata.setdefault("eval_id", eval_id)
        if baseline_id:
            metadata["baseline_id"] = baseline_id
            metadata["baseline_delta"] = delta
        model_version = model
        if model and "@" in model:
            try:
                resolved = resolve_model_ref(model)
                if resolved is not None:
                    model_version = "%s@%s" % (resolved["name"], resolved["version"])
            except Exception:
                pass
        report_dict = _eval_report_payload(report, metadata)
        entry = {
            "id": eval_id,
            "name": name,
            "passed": int(getattr(report, "passed", 0)),
            "total": int(getattr(report, "total", 0)),
            "failed": int(getattr(report, "failed", 0)),
            "errors": int(getattr(report, "errors", 0)),
            "pass_rate": float(getattr(report, "pass_rate", 0.0)),
            "mean_score": getattr(report, "mean_score", None),
            "duration_ms": getattr(report, "duration_ms", None),
            "total_cost": getattr(report, "total_cost", None),
            "usage": dict(getattr(report, "usage", {}) or {}),
            "model_version": model_version,
            "baseline_id": baseline_id,
            "baseline_delta": delta,
            "metadata": metadata,
            "report_json": _dump(report_dict),
            "created_at": _now(),
        }
        saved = store.record_eval(entry)
        saved["diff"] = diff
        # Only touch the caller's report once the ledger write succeeded.
        report.metadata.update(metadata)
        try:
            report.baseline_diff = diff
        except Exception:
            pass
        _fire("eval", saved)
        return saved
    except Exception as exc:
        _log.warning("eval ledger write failed: %s", exc)
        return None


__all__ = [
    "DEFAULT_DB",
    "StateError",
    "StateStore",
    "SqliteStateStore",
    "MemoryStateStore",
    "UsageMeter",
    "configure_state",
    "reset_state",
    "state_db_path",
    "state_enabled",
    "register_model",
    "resolve_model_ref",
    "resolve_model_binding",
    "parse_model_ref",
    "promote_model",
    "rollback_model",
    "register_hook",
    "price_for",
    "cost_for",
    "set_price",
    "register_price_source",
    "normalise_usage",
    "measure",
    "record_usage",
    "record_eval_report",
]
