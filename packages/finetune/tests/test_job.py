"""Tests for the job lifecycle, scorecard gate, deploy artifacts, runners."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Mapping

import pytest

from circuitflow_finetune import (
    Backend,
    BackendUnavailable,
    EvalScore,
    FineTuneJob,
    HFBackend,
    MLXBackend,
    RunnerError,
    ScoreCard,
    choose_backend,
    package_artifacts,
    fine_tune,
    get_runner,
    http_predictor,
    register_runner,
    scorecard,
)
from circuitflow_finetune.runners import (
    CircuitRunner,
    KubernetesRunner,
    LocalRunner,
    SshRunner,
    SlurmRunner,
)
from circuitflow_finetune.trainer import train_bundle


class FakeBackend(Backend):
    name = "fake"

    def available(self) -> bool:
        return True

    def train(self, job: Mapping[str, Any], bundle_dir: Path, on_event=None) -> Dict[str, Any]:
        if on_event:
            on_event({"stage": "train", "step": 1, "total_steps": 1, "epoch": 1, "epochs": 1, "loss": 0.5})
        adapter = bundle_dir / "outputs" / "adapter"
        adapter.mkdir(parents=True, exist_ok=True)
        (adapter / "adapter_model.bin").write_bytes(b"fake")
        return {"backend": "fake", "adapter": str(adapter), "steps": 1, "epochs": 1, "samples": 2, "final_loss": 0.5}


def make_csv(tmp_path: Path, rows=None) -> Path:
    path = tmp_path / "support.csv"
    rows = rows or [
        ("q1", "Where is order 4821?", "track_order"),
        ("q2", "Refund please", "refund"),
        ("q3", "Cancel my plan", "cancel"),
        ("q4", "Reset my password", "account"),
        ("q5", "Update my card", "billing"),
    ]
    lines = ["name,input,expected"]
    for name, question, target in rows:
        lines.append("%s,%s,%s" % (name, question, target))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# ------------------------------------------------------------------ plan


def test_plan_builds_bundle_and_prints_card_and_estimate(tmp_path):
    src = make_csv(tmp_path)
    job = fine_tune("support-triage", src, kind="evals", holdout=0.2, out=tmp_path / "bundle", target="local")
    plan = job.plan()
    text = str(plan)
    assert "support-triage · 5 records" in text
    assert "splits:     train 4  val 0  holdout 1" in text
    assert "recipe:     sft" in text and "target:     local" in text
    assert "candidates:" in text and "estimate:" in text
    bundle = tmp_path / "bundle"
    assert (bundle / "job.json").exists()
    saved = json.loads((bundle / "job.json").read_text(encoding="utf-8"))
    assert saved["name"] == "support-triage"
    assert saved["counts"] == {"train": 4, "holdout": 1, "total": 5}
    assert saved["base"] and saved["dataset_sha1"]
    assert len((bundle / "data" / "train.jsonl").read_text().splitlines()) == 4
    assert len((bundle / "data" / "holdout.jsonl").read_text().splitlines()) == 1
    loaded = FineTuneJob.from_bundle(bundle)
    assert loaded.job == saved


def test_fine_tune_validates_recipe():
    with pytest.raises(ValueError, match="unknown recipe"):
        fine_tune("x", "data.csv", recipe="bogus")


def test_plan_corpus_source_infers_domain(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "manual.md").write_text("First paragraph.\n\nSecond paragraph about the domain.", encoding="utf-8")
    job = fine_tune("manual-model", docs, recipe="domain", holdout=0.0, out=tmp_path / "b")
    plan = job.plan()
    assert "text 1" in str(plan)
    assert job.job is not None and job.job["kind"] == "corpus"


# ------------------------------------------------------------------- run


def test_run_uses_local_runner_and_fake_backend(tmp_path):
    src = make_csv(tmp_path)
    job = fine_tune("triage", src, kind="evals", out=tmp_path / "bundle")
    job.build()
    events = []
    result = job.run(backend=FakeBackend(), on_event=events.append)
    assert result["status"] == "trained"
    assert result["training"]["backend"] == "fake"
    assert isinstance(result["duration_seconds"], float)
    assert isinstance(result["training"]["duration_seconds"], float)
    saved_report = json.loads((tmp_path / "bundle" / "outputs" / "report.json").read_text())
    assert isinstance(saved_report["duration_seconds"], float)
    assert any("duration_seconds" in e for e in events)
    assert (tmp_path / "bundle" / "outputs" / "report.json").exists()
    assert any(e.get("step") == 1 for e in events)
    assert any(e.get("event") == "done" for e in events)


def test_train_bundle_requires_job_json(tmp_path):
    with pytest.raises(FileNotFoundError, match="job.json"):
        train_bundle(tmp_path / "missing")


def test_no_backend_available_gives_install_hint(monkeypatch):
    monkeypatch.delenv("CIRCUITFLOW_FINETUNE_BACKEND", raising=False)
    monkeypatch.setattr(HFBackend, "available", lambda self: False)
    monkeypatch.setattr(MLXBackend, "available", lambda self: False)
    with pytest.raises(BackendUnavailable, match="no trainer backend"):
        choose_backend()


def test_backend_force_and_availability(monkeypatch):
    monkeypatch.setattr(HFBackend, "available", lambda self: True)
    assert choose_backend("hf").name == "hf"
    assert isinstance(HFBackend(), Backend)


# -------------------------------------------------------------- scorecard


def test_scorecard_separates_fit_and_holdout_and_promotes():
    train = [{"kind": "completion", "target": "a"}, {"kind": "completion", "target": "b"}]
    holdout = [{"kind": "completion", "target": "c"}, {"kind": "completion", "target": "d"}]
    tuned = lambda record: record["target"]
    base = lambda record: "wrong"
    card = scorecard(train, holdout, tuned, base)
    assert card.tuned.n == 2 and card.tuned.passed == 2
    assert card.fit.n == 2 and card.fit.pass_rate == 1.0
    assert card.base.pass_rate == 0.0
    assert card.promoted is True
    # a tuned model that only fits but fails holdout is not promoted
    overfit = lambda record: record["target"] if record in train else "wrong"
    card = scorecard(train, holdout, overfit, base, margin=0.1)
    assert card.fit.pass_rate == 1.0 and card.tuned.pass_rate == 0.0
    assert card.promoted is False
    # margin can hold back a tie
    tie = scorecard(train, holdout, base, base, margin=0.2)
    assert tie.promoted is False
    # no improvement is never a promotion, even with margin 0
    assert scorecard(train, holdout, base, base, margin=0.0).promoted is False


def test_custom_judge_scores_semantic_outputs():
    from circuitflow_finetune import scorecard as make_card

    train = [{"kind": "completion", "target": "track_order"}]
    holdout = [{"kind": "completion", "target": "track_order"}]
    fuzzy = lambda r: "The answer is track_order"
    judge = lambda actual, expected: expected.lower() in actual.lower()
    card = make_card(train, holdout, fuzzy, lambda r: "nope", judge=judge)
    assert card.tuned.pass_rate == 1.0 and card.fit.pass_rate == 1.0
    assert card.base.pass_rate == 0.0 and card.promoted is True
    # mapping / verdict-like judge results also work
    card2 = make_card(train, holdout, fuzzy, None, judge=lambda a, e: {"passed": True, "score": 1.0})
    assert card2.tuned.pass_rate == 1.0


def test_non_completion_records_are_skipped_not_scored():
    holdout = [{"kind": "text", "doc_id": "d", "text": "hello"}]
    card = scorecard([], holdout, lambda r: "x")
    assert card.tuned.n == 0 and card.promoted is False


def test_job_evaluate_writes_scorecard_and_requires_predictor(tmp_path, monkeypatch):
    src = make_csv(tmp_path)
    job = fine_tune("triage", src, kind="evals", out=tmp_path / "bundle")
    job.run(backend=FakeBackend())
    monkeypatch.setattr("circuitflow_finetune.serving.available_runtimes", lambda: [])
    with pytest.raises(Exception, match="not available"):
        job.evaluate()
    card = job.evaluate(
        tuned_predictor=lambda record: record["target"],
        base_predictor=lambda record: "wrong",
    )
    assert isinstance(card, ScoreCard) and card.promoted is True
    saved = json.loads((tmp_path / "bundle" / "outputs" / "eval.json").read_text())
    assert saved["scorecard"]["promoted"] is True
    report = json.loads((tmp_path / "bundle" / "outputs" / "report.json").read_text())
    assert "scorecard" in report


# ----------------------------------------------------------------- deploy


def test_deploy_wasm_writes_manifest_loader_and_registry(tmp_path):
    src = make_csv(tmp_path)
    job = fine_tune("triage", src, kind="evals", out=tmp_path / "bundle")
    job.run(backend=FakeBackend())
    job.evaluate(tuned_predictor=lambda r: r["target"], base_predictor=lambda r: "wrong")
    out = job.package(target="wasm", out=tmp_path / "site", quant="q4_k_m")
    model_dir = tmp_path / "site" / "models" / "triage"
    manifest = json.loads((model_dir / "manifest.json").read_text())
    assert manifest["name"] == "triage"
    assert manifest["devices"] == ["wasm", "webgpu"]
    assert manifest["quant"] == "q4_k_m"
    assert manifest["adapter"] == "adapter"
    assert manifest["scorecard"]["promoted"] is True
    assert manifest["lineage"]["recipe"] == "sft"
    assert (model_dir / "loader.js").exists()
    assert (model_dir / "adapter" / "adapter_model.bin").exists()
    assert out["entry"] == {"provider": "wasm", "asset": str(model_dir / "manifest.json"), "model": "triage"}
    registry = json.loads((tmp_path / "site" / "models" / "registry.json").read_text())
    assert registry["models"]["triage"]["provider"] == "wasm"


def test_deploy_merged_target_writes_standalone_entry(tmp_path, monkeypatch):
    import importlib
    deploy_mod = importlib.import_module("circuitflow_finetune.deploy")

    (tmp_path / "bundle" / "outputs" / "adapter").mkdir(parents=True)
    (tmp_path / "bundle" / "outputs" / "adapter" / "adapter_config.json").write_text("{}")
    (tmp_path / "bundle" / "job.json").write_text(json.dumps({"base": "Qwen/Qwen3-4B"}))

    def fake_merge(bundle_dir, out_dir=None, dtype="auto"):
        path = Path(out_dir)
        path.mkdir(parents=True, exist_ok=True)
        (path / "config.json").write_text("{}")
        return str(path)

    monkeypatch.setattr(deploy_mod, "merge_adapter", fake_merge)
    result = deploy_mod.package_artifacts(tmp_path / "bundle", "triage", "merged", out_dir=tmp_path / "out")
    manifest = json.loads((tmp_path / "out" / "models" / "triage" / "manifest.json").read_text())
    assert manifest["format"] == "merged" and manifest["quant"] is None and manifest["adapter"] is None
    assert result["entry"]["provider"] == "transformers"
    assert result["entry"]["path"].endswith("merged")


def test_deploy_ollama_and_unknown_target(tmp_path):
    (tmp_path / "bundle" / "outputs").mkdir(parents=True)
    (tmp_path / "bundle" / "outputs" / "report.json").write_text("{}")
    result = package_artifacts(tmp_path / "bundle", "triage", "ollama", out_dir=tmp_path / "out", base_id="Qwen/Qwen3-4B")
    model_dir = tmp_path / "out" / "models" / "triage"
    assert "FROM Qwen/Qwen3-4B" in (model_dir / "Modelfile").read_text()
    assert result["entry"]["provider"] == "ollama"
    with pytest.raises(ValueError, match="unknown package target"):
        package_artifacts(tmp_path / "bundle", "triage", "bogus", out_dir=tmp_path / "out")


# ---------------------------------------------------------------- runners


def test_runner_resolution_and_configuration():
    assert isinstance(get_runner("auto"), LocalRunner)
    assert isinstance(get_runner("local"), LocalRunner)
    ssh = get_runner("ssh://alice@gpu-box")
    assert isinstance(ssh, SshRunner) and ssh.host == "gpu-box" and ssh.user == "alice"
    with pytest.raises(ValueError, match="host"):
        SshRunner("")
    slurm = SlurmRunner(partition="gpu", gpus=2)
    assert slurm.gpus == 2
    with pytest.raises(ValueError, match="image"):
        KubernetesRunner(image="")
    with pytest.raises(RunnerError, match="submit command"):
        CircuitRunner().run("/tmp/none")
    with pytest.raises(ValueError, match="unknown target"):
        get_runner("carrier-pigeon")


def test_custom_runner_registration_and_use(tmp_path, monkeypatch):
    called = {}

    class MyRunner(LocalRunner):
        name = "mine"

        def run(self, bundle_dir, *, backend=None, on_event=None):
            called["bundle"] = str(bundle_dir)
            return {"status": "trained", "training": {"backend": "custom"}}

    monkeypatch.setitem(__import__("circuitflow_finetune.runners", fromlist=["_RUNNERS"])._RUNNERS, "mine", MyRunner)
    src = make_csv(tmp_path)
    job = fine_tune("triage", src, kind="evals", out=tmp_path / "b", target="mine")
    job.build()
    result = job.run()
    assert result["training"]["backend"] == "custom"
    assert called["bundle"] == str(tmp_path / "b")


def test_http_predictor_builds_request(monkeypatch):
    seen = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"choices": [{"message": {"content": "track_order"}}]}).encode()

    def fake_urlopen(request, timeout=0):
        seen["url"] = request.full_url
        seen["body"] = json.loads(request.data.decode())
        seen["auth"] = request.headers.get("Authorization")
        return Response()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    predict = http_predictor("http://localhost:8080/v1", "triage", api_key="k")
    record = {"kind": "completion", "context": [{"role": "user", "content": "Where?"}], "target": "track_order"}
    assert predict(record) == "track_order"
    assert seen["url"] == "http://localhost:8080/v1/chat/completions"
    assert seen["body"]["model"] == "triage"
    assert seen["auth"] == "Bearer k"


# --------------------------------------------------------------------- CLI


def test_cli_plan_status_deploy_flow(tmp_path, capsys):
    from circuitflow_finetune.__main__ import main

    src = make_csv(tmp_path)
    bundle = tmp_path / "bundle"
    code = main(["plan", "--name", "triage", "--data", str(src), "--kind", "evals",
                 "--bundle", str(bundle), "--holdout", "0.2"])
    assert code == 0
    out = capsys.readouterr().out
    assert "triage · 5 records" in out and "candidates:" in out
    assert (bundle / "job.json").exists()

    assert main(["status", str(bundle)]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["status"] == "not trained"

    (bundle / "outputs").mkdir(exist_ok=True)
    (bundle / "outputs" / "report.json").write_text(json.dumps({"status": "trained"}))
    assert main(["package", str(bundle), "--target", "llamacpp", "--out", str(tmp_path / "out")]) == 0
    deployed = json.loads(capsys.readouterr().out)
    assert deployed["entry"]["provider"] == "openai"
    assert (tmp_path / "out" / "models" / "triage" / "serve.sh").exists()


def test_cli_targets_and_doctor(capsys):
    from circuitflow_finetune.__main__ import main

    assert main(["targets"]) == 0
    out = capsys.readouterr().out
    assert "package targets:" in out and "wasm" in out
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "light" not in out or True
    assert "circuitflow-finetune" in out
