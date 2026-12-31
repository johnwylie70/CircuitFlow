"""The local MLOps ledger: versions, promotions, pricing, eval tracking and hooks."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

import pytest

from cogerra import agent, evalkit, models, state
from cogerra.__main__ import main
from cogerra.models.base import Reply, Usage


def test_sqlite_state_store_versions_aliases_and_rollback(tmp_path):
    db = tmp_path / "state.db"
    store = state.SqliteStateStore(db)
    first = store.register_model(
        "support-triage", content_hash="aaaa",
        bundle_path="/bundles/1", manifest_path="/bundles/1/manifest.json",
        entry={"provider": "fake", "model": "support-triage"},
        scorecard={"tuned": {"pass_rate": 0.8, "n": 10}, "promoted": True},
        lineage={"dataset_sha1": "d1"},
    )
    assert first["version"] == 1 and first["created"] is True
    # Same content hash dedupes instead of minting a second version.
    again = store.register_model("support-triage", content_hash="aaaa")
    assert again["version"] == 1 and again["created"] is False

    second = store.register_model("support-triage", content_hash="bbbb",
                                  bundle_path="/bundles/2",
                                  entry={"provider": "fake", "model": "support-triage"})
    assert second["version"] == 2

    promoted = store.promote("support-triage", 1, alias="prod", by="alice", note="first")
    assert promoted["version"] == 1 and promoted["previous_version"] is None
    promoted2 = store.promote("support-triage", 2, alias="prod", by="bob", note="second")
    assert promoted2["version"] == 2 and promoted2["previous_version"] == 1
    assert store.get_model("support-triage", alias="prod")["version"] == 2

    rolled = store.rollback("support-triage", alias="prod", by="carol", note="regression")
    assert rolled["version"] == 1
    assert store.get_model("support-triage", alias="prod")["version"] == 1
    history = store.history("support-triage")
    assert [(h["action"], h["version"]) for h in history[:2]] == [("rollback", 1), ("promote", 2)]
    assert history[0]["by"] == "carol"
    assert store.list_models()[0]["versions"] == 2
    store.close()


def test_pricing_defaults_override_sources_and_missing_is_none(tmp_path):
    store = state.SqliteStateStore(tmp_path / "state.db")
    state.configure_state(path=tmp_path / "state.db")
    seeded = store.get_price("gpt-4o-mini")
    assert seeded is not None and seeded["input"] > 0 and seeded["unit"] == 1_000_000
    assert state.cost_for("gpt-4o-mini", {"input_tokens": 1000, "output_tokens": 500}) == pytest.approx(0.00045)

    store.set_price("acme/private", 1.0, 2.0, source="team rate card", effective_date="2026-01-01")
    assert state.cost_for("acme/private", {"input_tokens": 1_000_000, "output_tokens": 1_000_000}) == pytest.approx(3.0)
    # CONFIG overrides the local table without mutating it.
    cfg = {"pricing": {"acme/private": {"input": 0.0, "output": 0.0}}}
    assert state.cost_for("acme/private", {"input_tokens": 1_000_000, "output_tokens": 1_000_000}, config=cfg) == 0.0
    assert store.get_price("acme/private")["input"] == 1.0

    # No price row: unknown, never silently zero.
    assert state.price_for("unknown-model-xyz") is None
    assert state.cost_for("unknown-model-xyz", {"input_tokens": 10, "output_tokens": 10}) is None
    # A total without input/output split cannot be priced honestly either.
    assert state.cost_for("gpt-4o-mini", {"total_tokens": 100}) is None
    # Cache tokens are priced when the provider reports them.
    cached = state.cost_for("gpt-4o-mini", {
        "input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 1_000_000,
    })
    assert cached == pytest.approx(0.075)

    calls = []
    state.register_price_source(lambda model, binding=None: calls.append(model) or (
        {"input": 4.0, "output": 8.0} if model == "custom-endpoint" else None
    ))
    assert state.price_for("custom-endpoint")["input"] == 4.0
    assert "custom-endpoint" in calls
    store.close()


def _priced_agent_model():
    class PricedFake:
        name = "gpt-4o-mini"
        window = 128000
        supports_tools = False

        def complete(self, messages, tools=None, **kwargs):
            return Reply(text="ok", usage=Usage(prompt_tokens=1000, completion_tokens=500, total_tokens=1500))

    return PricedFake()


def test_eval_auto_records_usage_cost_and_baseline_delta(tmp_path):
    state.configure_state(path=tmp_path / "state.db")
    model = _priced_agent_model()

    @agent(model=model, system="Reply ok")
    def answer(question: str) -> str:
        return question

    cases = [{"name": "a", "input": "hi", "expected": "ok"}]
    first = evalkit.evaluate(answer, cases, metadata={"name": "support-suite"})
    assert first.usage == {"input_tokens": 1000, "output_tokens": 500, "total_tokens": 1500}
    assert first.total_cost == pytest.approx(0.00045)
    assert first.metadata["eval_id"].startswith("eval_")
    assert "baseline_id" not in first.metadata

    # The second run compares automatically with the previous same-named run.
    state.configure_state(path=tmp_path / "state.db")
    second = evalkit.evaluate(
        lambda _: "bad", [{"name": "a", "input": "hi", "expected": "ok"}],
        metadata={"name": "support-suite"},
    )
    assert second.metadata["baseline_id"] == first.metadata["eval_id"]
    assert second.metadata["baseline_delta"] == -1.0

    store = state.SqliteStateStore(tmp_path / "state.db")
    evals = store.list_evals(name="support-suite")
    assert len(evals) == 2
    first_rec = store.get_eval(first.metadata["eval_id"])
    assert first_rec["model_version"] == "gpt-4o-mini"
    assert first_rec["total_cost"] == pytest.approx(0.00045)
    assert first_rec["baseline_id"] is None
    store.close()


def test_eval_ledger_stores_compact_outcomes_by_default_and_full_reports_opt_in(tmp_path):
    state.configure_state(path=tmp_path / "state.db")
    secret_input = "customer-private-input-123"
    secret_output = "model-private-output-456"
    secret_expected = "expected-private-789"
    cases = [{"name": "private-case", "input": secret_input, "expected": secret_expected}]

    first = evalkit.evaluate(lambda _: secret_expected, cases, metadata={"name": "compact-suite"})
    # The compact blob still supports exact fixed/regressed diffs.
    second = evalkit.evaluate(lambda _: secret_output, cases, metadata={"name": "compact-suite"})
    assert second.metadata["baseline_id"] == first.metadata["eval_id"]
    assert second.metadata["baseline_delta"] == -1.0
    assert second.baseline_diff["regressed"] == ["private-case"]

    conn = sqlite3.connect(tmp_path / "state.db")
    blob = conn.execute(
        "SELECT report_json FROM eval_runs WHERE id = ?", (first.metadata["eval_id"],)
    ).fetchone()[0]
    conn.close()
    assert secret_input not in blob and secret_output not in blob and secret_expected not in blob
    stored = json.loads(blob)
    assert stored["results"] == [{"name": "private-case", "passed": True, "score": 1.0}]
    assert stored["total"] == 1 and stored["passed"] == 1

    # Opt-in full report keeps the detailed per-case evidence in the ledger.
    state.reset_state()
    state.configure_state(path=tmp_path / "full.db", full_reports=True)
    report = evalkit.evaluate(lambda _: secret_output, cases, metadata={"name": "full-suite"})
    conn = sqlite3.connect(tmp_path / "full.db")
    full_blob = conn.execute(
        "SELECT report_json FROM eval_runs WHERE id = ?", (report.metadata["eval_id"],)
    ).fetchone()[0]
    conn.close()
    assert secret_input in full_blob and secret_output in full_blob


def test_async_eval_meters_usage_and_cost_per_task(tmp_path):
    state.configure_state(path=tmp_path / "state.db")
    model = _priced_agent_model()

    @agent(model=model, system="Reply ok")
    def answer(question: str) -> str:
        return question

    import asyncio

    report = asyncio.run(evalkit.evaluate_async(
        answer,
        [{"name": "a", "input": "a", "expected": "ok"},
         {"name": "b", "input": "b", "expected": "ok"}],
        concurrency=2,
        metadata={"name": "async-suite"},
    ))
    assert report.usage == {"input_tokens": 2000, "output_tokens": 1000, "total_tokens": 3000}
    assert report.total_cost == pytest.approx(0.0009)
    assert report.metadata["eval_id"].startswith("eval_")


def test_versioned_model_binding_resolves_alias_and_tracks_resolved_version(tmp_path):
    store = state.SqliteStateStore(tmp_path / "state.db")
    store.register_model(
        "support-triage", content_hash="v1",
        entry={"provider": "fake", "model": "support-triage", "replies": ["ok"]},
    )
    store.register_model(
        "support-triage", content_hash="v2",
        entry={"provider": "fake", "model": "support-triage", "replies": ["ok"]},
    )
    store.promote("support-triage", 1, alias="prod", by="alice")
    store.close()
    state.configure_state(path=tmp_path / "state.db")

    resolved = models.make("support-triage@prod")
    assert resolved.name == "support-triage"
    with pytest.raises(Exception, match="not in the state ledger"):
        models.make("support-triage@staging")

    @agent(model="support-triage@prod", system="Reply ok")
    def route(question: str) -> str:
        return question

    report = evalkit.evaluate(route, [{"name": "a", "input": "hi", "expected": "ok"}],
                              metadata={"name": "versioned"})
    store = state.SqliteStateStore(tmp_path / "state.db")
    rec = store.get_eval(report.metadata["eval_id"])
    assert rec["model_version"] == "support-triage@1"
    store.close()


def test_minimal_custom_state_store_still_gets_auto_baselines():
    """A third-party StateStore need not implement the optional helper methods."""
    class MinimalStore:
        def __init__(self):
            self.rows = []

        def record_eval(self, entry):
            self.rows.append(dict(entry))
            return entry

        def list_evals(self, limit=20, name=None):
            rows = [r for r in self.rows if not name or r["name"] == name]
            return list(reversed(rows[-limit:]))

        def get_eval(self, eval_id):
            return next((r for r in self.rows if r["id"] == eval_id), None)

    store = MinimalStore()
    state.configure_state(store=store)
    first = evalkit.evaluate(lambda x: x, [{"input": "a", "expected": "a"}],
                             metadata={"name": "custom-suite"})
    second = evalkit.evaluate(lambda x: "bad", [{"input": "a", "expected": "a"}],
                              metadata={"name": "custom-suite"})
    assert first.metadata["eval_id"] and "baseline_id" not in first.metadata
    assert second.metadata["baseline_id"] == first.metadata["eval_id"]
    assert second.metadata["baseline_delta"] == -1.0
    assert len(store.rows) == 2


def test_hooks_fire_and_failures_never_break_work(tmp_path):
    state.configure_state(path=tmp_path / "state.db")
    seen = []
    state.register_hook("model.registered", lambda rec: seen.append(("registered", rec["version"])))
    state.register_hook("model.promoted", lambda rec: seen.append(("promoted", rec["version"])))
    state.register_hook("model.promoted", lambda rec: (_ for _ in ()).throw(RuntimeError("broken hook")))
    state.register_model("m", entry={"provider": "fake"}, content_hash="h1")
    state.promote_model("m", 1, alias="prod")
    assert ("registered", 1) in seen and ("promoted", 1) in seen

    # A broken store cannot break an eval.
    class Broken:
        def record_eval(self, entry):
            raise RuntimeError("db down")

        def previous_eval(self, *a, **k):
            raise RuntimeError("db down")

    state.configure_state(store=Broken())
    report = evalkit.evaluate(lambda x: x, [{"input": "a", "expected": "a"}])
    assert report.ok and "eval_id" not in report.metadata


def test_cli_models_pricing_state_receipts_and_json(tmp_path, capsys):
    db = tmp_path / "state.db"
    store = state.SqliteStateStore(db)
    store.register_model(
        "support-triage", content_hash="v1",
        entry={"provider": "fake", "model": "support-triage"},
        scorecard={"tuned": {"pass_rate": 0.9, "n": 10}, "base": {"pass_rate": 0.7}, "promoted": True},
        lineage={"dataset_sha1": "abc"},
        manifest_path="/tmp/manifest.json", bundle_path="/tmp/bundle",
    )
    store.register_model("support-triage", content_hash="v2", entry={"provider": "fake"})
    store.close()

    assert main(["models", "list", "--state-db", str(db)]) == 0
    out = capsys.readouterr().out
    assert "support-triage" in out and "2 versions" in out

    assert main(["models", "promote", "support-triage@1", "--to", "prod",
                 "--by", "alice", "--state-db", str(db)]) == 0
    out = capsys.readouterr().out
    assert "promoted support-triage@1" in out and "prod" in out and str(db) in out

    assert main(["models", "promote", "support-triage@2", "--to", "prod",
                 "--by", "bob", "--state-db", str(db)]) == 0
    capsys.readouterr()
    assert main(["models", "show", "support-triage", "--json", "--state-db", str(db)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["version"] == 2
    assert payload["aliases"] == {"prod": 2}

    assert main(["models", "rollback", "support-triage", "--to", "prod",
                 "--by", "carol", "--state-db", str(db)]) == 0
    out = capsys.readouterr().out
    assert "rolled back prod → @1" in out

    assert main(["pricing", "set", "acme/model", "--input", "1.5", "--output", "3",
                 "--state-db", str(db)]) == 0
    assert "set acme/model" in capsys.readouterr().out
    assert main(["pricing", "show", "acme/model", "--json", "--state-db", str(db)]) == 0
    price = json.loads(capsys.readouterr().out)
    assert price["input"] == 1.5 and price["output"] == 3.0

    assert main(["state", "show", "--json", "--state-db", str(db)]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["models"] == 1 and info["model_versions"] == 2 and info["prices"] >= 1
    assert info["aliases"] == {"support-triage": {"prod": 1}}
    assert main(["state", "export", "--json", "--state-db", str(db)]) == 0
    exported = json.loads(capsys.readouterr().out)
    assert exported["versions"]["support-triage"][0]["version"] == 2
    assert exported["prices"]


def test_cli_eval_prints_receipt_and_records_eval(tmp_path, capsys):
    db = tmp_path / "state.db"
    target = tmp_path / "agent.py"
    target.write_text(
        "def classify(text):\n"
        "    return 'urgent' if 'down' in text else 'normal'\n"
    )
    dataset = tmp_path / "cases.jsonl"
    dataset.write_text("\n".join([
        json.dumps({"name": "a", "input": "down", "expected": "urgent"}),
        json.dumps({"name": "b", "input": "thanks", "expected": "normal"}),
    ]))
    # The eval CLI uses COGERRA_STATE_DB; point the ledger there for this test.
    os.environ["COGERRA_STATE_DB"] = str(db)
    os.environ.pop("COGERRA_STATE", None)
    try:
        assert main(["eval", str(target), "--entry", "classify", "--dataset", str(dataset)]) == 0
    finally:
        os.environ.pop("COGERRA_STATE_DB", None)
    captured = capsys.readouterr()
    payload = json.loads(captured.out.strip().splitlines()[-1])
    assert payload["eval_id"].startswith("eval_") and payload["ok"]
    assert "✓ 2/2 passed" in captured.err and payload["eval_id"] in captured.err
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT COUNT(*) FROM eval_runs").fetchone()[0] == 1
    conn.close()

    # A second run auto-compares with the first and names the regression.
    dataset.write_text(json.dumps({"name": "a", "input": "down", "expected": "normal"}) + "\n"
                       + json.dumps({"name": "b", "input": "thanks", "expected": "normal"}) + "\n")
    os.environ["COGERRA_STATE_DB"] = str(db)
    os.environ.pop("COGERRA_STATE", None)
    try:
        assert main(["eval", str(target), "--entry", "classify", "--dataset", str(dataset)]) == 1
    finally:
        os.environ.pop("COGERRA_STATE_DB", None)
    captured = capsys.readouterr()
    second = json.loads(captured.out.strip().splitlines()[-1])
    assert second["auto_baseline"]["id"] == payload["eval_id"]
    assert second["auto_baseline"]["diff"]["regressed"] == ["a"]
    assert "1 regressed" in captured.err
