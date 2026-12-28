"""Fine-tune packaging registers versions/aliases in the local state ledger."""

from __future__ import annotations

import json
from pathlib import Path

from circuitflow import state
from circuitflow_finetune import fine_tune


def make_csv(tmp_path: Path) -> Path:
    path = tmp_path / "support.csv"
    path.write_text(
        "name,input,expected\n"
        "q1,Where is order 4821?,track_order\n"
        "q2,Refund please,refund\n"
        "q3,Cancel my plan,cancel\n"
        "q4,Reset my password,account\n",
        encoding="utf-8",
    )
    return path


def test_package_and_promote_register_versioned_model(tmp_path):
    store = state.MemoryStateStore(seed_prices=False)
    state.configure_state(store=store)
    try:
        job = fine_tune("triage", make_csv(tmp_path), kind="evals", out=tmp_path / "bundle")
        job.build()
        result = job.package(target="ollama", out=tmp_path / "out")
        assert result["model_version"] == 1 and result["model_hash"]
        assert result["entry"]["provider"] == "ollama"
        record = store.get_model("triage", version=1)
        assert record is not None and "scorecard" in record
        assert record["entry"]["provider"] == "ollama"

        promoted = job.promote("prod", by="alice", note="first release")
        assert promoted["version"] == 1 and promoted["alias"] == "prod"
        assert store.get_model("triage", alias="prod")["version"] == 1

        # Same portable output dedupes; a changed target creates version 2.
        again = job.package(target="ollama", out=tmp_path / "out")
        assert again["model_version"] == 1
        second = job.package(target="llamacpp", out=tmp_path / "out2")
        assert second["model_version"] == 2
        job.promote("prod", version=2, by="bob")
        rolled = job.rollback("prod", by="bob")
        assert rolled["version"] == 1 and store.get_model("triage", alias="prod")["version"] == 1
    finally:
        state.reset_state()


def test_finetune_cli_promote_and_rollback(tmp_path, capsys):
    store = state.MemoryStateStore(seed_prices=False)
    state.configure_state(store=store)
    try:
        job = fine_tune("cli-triage", make_csv(tmp_path), kind="evals", out=tmp_path / "bundle")
        job.build()
        job.package(target="ollama", out=tmp_path / "out")
        job.package(target="llamacpp", out=tmp_path / "out2")
        from circuitflow_finetune.__main__ import main

        assert main(["promote", str(tmp_path / "bundle"), "--to", "prod", "--by", "alice"]) == 0
        assert "promoted cli-triage@2" in capsys.readouterr().out
        assert main(["promote", str(tmp_path / "bundle"), "--to", "prod", "--version", "1", "--json"]) == 0
        assert json.loads(capsys.readouterr().out)["version"] == 1
        assert main(["rollback", str(tmp_path / "bundle"), "--to", "prod"]) == 0
        assert "rolled back prod" in capsys.readouterr().out
        assert store.get_model("cli-triage", alias="prod")["version"] == 2
    finally:
        state.reset_state()


def test_package_keeps_working_when_state_is_disabled(tmp_path):
    state.configure_state(enabled=False)
    try:
        job = fine_tune("triage-off", make_csv(tmp_path), kind="evals", out=tmp_path / "bundle")
        job.build()
        result = job.package(target="ollama", out=tmp_path / "out")
        assert "model_version" not in result
        assert json.loads((tmp_path / "out" / "models" / "registry.json").read_text())["models"]["triage-off"]["provider"] == "ollama"
    finally:
        state.reset_state()
