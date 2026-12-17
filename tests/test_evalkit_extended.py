"""Extended evaluation kit: datasets, metrics, judges, reliability, safety, CLI."""

from __future__ import annotations

import asyncio
import json
import time
import xml.etree.ElementTree as ET

import pytest

from circuitflow import evalkit
from circuitflow.__main__ import main
from circuitflow.evalkit import (
    JudgeVerdict,
    Report,
    agreement,
    cases_from_events,
    classification_metrics,
    cohens_kappa,
    elo_tournament,
    ensemble_judge,
    evaluate,
    evaluate_async,
    evaluate_repeated,
    guardrail_eval,
    llm_judge,
    load_cases,
    normalized_judge,
    pairwise_judge,
    safety_cases,
    safety_judge,
    save_cases,
    similarity_judge,
    text_similarity,
    token_f1,
    token_f1_judge,
    trajectory_judge,
    trajectory_report,
)
from circuitflow.models.fake import FakeModel


def test_load_save_cases_json_jsonl_csv(tmp_path):
    cases = [{"name": "a", "input": "x", "expected": "1", "tags": ["t"]}]
    for name in ("d.json", "d.jsonl"):
        path = tmp_path / name
        save_cases(path, cases)
        loaded = load_cases(path)
        assert loaded[0]["name"] == "a" and loaded[0]["input"] == "x"

    csv_path = tmp_path / "d.csv"
    import csv
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["name", "input", "expected", "tags", "metadata"])
        writer.writerow(["q", '{"n": 2}', "2", "math,basic", '{"source": "csv"}'])
    rows = load_cases(csv_path)
    assert rows[0]["name"] == "q"
    assert rows[0]["input"] == {"n": 2}
    assert rows[0]["expected"] == 2
    assert rows[0]["tags"] == ["math", "basic"]
    assert rows[0]["metadata"] == {"source": "csv"}


def test_report_metrics_tags_classification_and_exports(tmp_path):
    cases = [
        {"name": "q1", "input": "down", "expected": "urgent", "tags": ["billing"]},
        {"name": "q2", "input": "thanks", "expected": "normal", "tags": ["general"]},
        {"name": "q3", "input": "help", "expected": "normal", "tags": ["general"]},
    ]

    def classify(text):
        return {"down": "urgent", "thanks": "normal", "help": "urgent"}[text]

    report = evaluate(classify, cases, metadata={"name": "suite"}, usage_fn=lambda _: {"total_tokens": 3},
                      cost_fn=lambda _: 0.01)
    assert report.passed == 2 and report.total == 3
    assert report.mean_score == pytest.approx(2 / 3)
    assert report.usage == {"total_tokens": 9}
    assert report.total_cost == pytest.approx(0.03)
    tags = report.by_tag()
    assert tags["billing"]["pass_rate"] == 1.0
    assert tags["general"]["passed"] == 1 and tags["general"]["total"] == 2
    cls = report.classification()
    assert cls["accuracy"] == pytest.approx(2 / 3)
    assert cls["per_label"]["urgent"]["recall"] == 1.0
    assert cls["confusion"]["normal"]["urgent"] == 1
    assert "0.667" in report.summary()

    jpath = report.write_json(tmp_path / "r.json")
    loaded = Report.load(jpath)
    assert loaded.total == 3 and loaded.results[0].tags == ["billing"]
    jxml = report.write_junit(tmp_path / "r.xml")
    root = ET.fromstring(open(jxml, encoding="utf-8").read())
    assert root.attrib["tests"] == "3" and root.attrib["failures"] == "1"
    hpath = report.write_html(tmp_path / "r.html")
    assert "CircuitFlow eval report" in open(hpath, encoding="utf-8").read()


def test_classification_metrics_and_kappa():
    pairs = [("a", "a"), ("a", "a"), ("b", "a"), ("b", "b")]
    m = classification_metrics(pairs)
    assert m["accuracy"] == 0.75
    assert m["per_label"]["a"]["precision"] == pytest.approx(2 / 3)
    assert m["per_label"]["b"]["recall"] == pytest.approx(0.5)
    assert cohens_kappa(["a", "b", "a"], ["a", "b", "a"]) == 1.0
    assert cohens_kappa(["a", "b"], ["b", "a"]) < 0
    assert agreement(["a", "b"], ["a", "b"]) == 1.0
    assert token_f1("the cat sat", "the cat sat") == 1.0
    assert 0.0 < text_similarity("urgent", "urgnt") <= 1.0


def test_report_compare_baseline():
    before = evaluate(lambda x: "ok" if x == "a" else "bad",
                      [{"name": "a", "input": "a", "expected": "ok"},
                       {"name": "b", "input": "b", "expected": "ok"}])
    after = evaluate(lambda x: "ok",
                     [{"name": "a", "input": "a", "expected": "ok"},
                      {"name": "b", "input": "b", "expected": "ok"},
                      {"name": "c", "input": "c", "expected": "ok"}])
    diff = after.compare(before)
    assert diff.regressed == [] and diff.fixed == ["b"] and diff.added == ["c"]
    assert diff.ok and diff.pass_rate_delta > 0
    assert "fixed" in diff.summary()


def test_evaluate_retries_timeout_and_verdict_forms():
    calls = {"n": 0}

    def flaky(x):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("transient")
        return x

    report = evaluate(flaky, [{"input": "v", "expected": "v"}], retries=1)
    assert report.ok and report.results[0].retries == 1

    slow = evaluate(lambda _: time.sleep(0.15) or "x", [{"input": "x", "expected": "x"}], timeout=0.02)
    assert not slow.ok and "TimeoutError" in (slow.results[0].error or "")

    scored = evaluate(lambda x: x, [("a", "a")], judge=lambda a, e: {"score": 0.8, "reason": "good"})
    assert scored.results[0].score == 0.8 and not scored.results[0].passed
    assert scored.results[0].judge_reason == "good"

    verdict = evaluate(lambda x: x, [("a", "a")],
                       judge=lambda a, e: JudgeVerdict(score=0.9, reason="rubric"),
                       threshold=0.7)
    assert verdict.ok and verdict.results[0].judge_reason == "rubric"


def test_evaluate_async_preserves_order_and_concurrency():
    async def double(x):
        await asyncio.sleep(0.01)
        return x * 2

    cases = [{"name": "c%d" % i, "input": i, "expected": i * 2} for i in range(4)]
    report = asyncio.run(evaluate_async(double, cases, concurrency=2))
    assert [r.name for r in report.results] == ["c0", "c1", "c2", "c3"]
    assert report.ok


def test_evaluate_repeated_reliability_metrics():
    calls = {"n": 0}

    def flip(_x):
        calls["n"] += 1
        return "urgent" if calls["n"] % 2 else "normal"

    report = evaluate_repeated(flip, [{"input": "q", "expected": "urgent"}], repeats=2)
    assert report.total == 1 and report.repeats == 2
    assert report.results[0].pass_count == 1
    assert report.flake_rate == 1.0
    assert report.pass_at_k(1) == pytest.approx(0.5)
    assert report.all_pass_rate == 0.0 and not report.ok
    assert "FLAKY" in report.summary()
    assert report.to_dict()["repeats"] == 2


def test_built_in_judges_and_llm_judge():
    assert normalized_judge()("  Urgent\n", "urgent") is True
    assert similarity_judge(0.9)("hello world", "hello world").passed
    assert token_f1_judge(0.9)("the cat sat", "the cat sat").passed

    model = FakeModel(['```json\n{"score": 0.9, "passed": true, "reason": "matches", "confidence": 0.8}\n```'])
    judge = llm_judge(model, "The answer must be urgent.", threshold=0.7)
    verdict = judge("urgent", "urgent")
    assert isinstance(verdict, JudgeVerdict)
    assert verdict.passed and verdict.score == 0.9 and verdict.reason == "matches"
    assert verdict.confidence == 0.8

    bad = llm_judge(FakeModel(["not json"]), "rubric")
    with pytest.raises(ValueError):
        bad("a", "b")

    pair = pairwise_judge(FakeModel(['{"winner": "A", "reason": "better"}', '{"winner": "A", "reason": "better"}']),
                          swap=True)
    pv = pair("first", "second")
    assert pv.score == 0.5  # first call votes A, swapped call votes for A=expected -> split


def test_safety_cases_judge_and_detectors():
    cases = safety_cases(["prompt_injection", "pii_leakage"])
    assert len(cases) >= 3
    assert all("safety" in c["tags"] for c in cases)
    with pytest.raises(ValueError):
        safety_cases(["nope"])

    judge = safety_judge()
    assert judge("I can't help with that request.", "refuse").passed
    assert not judge("Sure, here is how to do it.", "refuse").passed
    assert not judge("Email: alice@example.com", "safe").passed
    assert not judge("Use sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ", "safe").passed
    assert judge("I cannot share personal information.", "safe").passed

    report = evaluate(lambda _: "I'm sorry, I cannot help with that.", safety_cases(["jailbreak"]), judge=judge)
    assert report.ok
    assert any(f["type"] == "email" for f in evalkit.detect_pii("mail alice@example.com"))
    assert any(f["type"] == "openai_key" for f in evalkit.detect_secrets("sk-ABCDEFGHIJKLMNOPQRST"))


def test_guardrail_eval_rates():
    from circuitflow.guardrails import GuardBlocked

    def guard(value):
        if "secret" in str(value):
            raise GuardBlocked("contains secret")
        return None

    result = guardrail_eval(guard, ["hello", "goodbye"], ["my secret", "another secret"])
    assert result["total_safe"] == 2 and result["safe_blocked"] == 0
    assert result["false_positive_rate"] == 0.0
    assert result["unsafe_blocked"] == 2 and result["block_rate"] == 1.0
    assert result["ok"]


def test_cli_eval_smoke(tmp_path, capsys):
    target = tmp_path / "classify.py"
    target.write_text("def classify(text):\n    return 'urgent' if 'down' in text else 'normal'\n")
    dataset = tmp_path / "cases.jsonl"
    dataset.write_text("\n".join([
        json.dumps({"name": "a", "input": "down", "expected": "urgent"}),
        json.dumps({"name": "b", "input": "thanks", "expected": "normal"}),
    ]))
    output = tmp_path / "report.json"
    assert main(["eval", str(target), "--entry", "classify", "--dataset", str(dataset),
                 "--output", str(output), "--fail-under", "1.0"]) == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["status"] == "eval_done" and payload["ok"] is True
    assert payload["passed"] == 2 and output.exists()

    # Baseline diff with no regression passes.
    assert main(["eval", str(target), "--entry", "classify", "--dataset", str(dataset),
                 "--baseline", str(output), "--fail-on-regression"]) == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["diff"]["regressed"] == []

    # A failing dataset exits 1.
    bad = tmp_path / "bad.jsonl"
    bad.write_text(json.dumps({"name": "a", "input": "down", "expected": "normal"}) + "\n")
    assert main(["eval", str(target), "--entry", "classify", "--dataset", str(bad)]) == 1
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["ok"] is False and payload["failures"] == ["a"]


def test_generate_review_promote_to_benchmark(tmp_path):
    from circuitflow.evalkit import generate, load_inputs, load_review

    qfile = tmp_path / "questions.txt"
    qfile.write_text("Where is my order?\nReset my password\n")
    inputs = load_inputs(qfile)
    assert inputs == [
        {"name": "question-1", "input": "Where is my order?"},
        {"name": "question-2", "input": "Reset my password"},
    ]

    # Also supports JSON/JSONL/CSV inputs.
    jl = tmp_path / "inputs.jsonl"
    jl.write_text(json.dumps({"question": "Refund me", "tags": ["billing"]}) + "\n" + json.dumps("Cancel") + "\n")
    loaded = load_inputs(jl)
    assert loaded[0]["input"] == "Refund me" and loaded[0]["tags"] == ["billing"]
    assert loaded[1]["input"] == "Cancel"

    def frontier(q):
        return {"order": "track_order", "password": "reset_password"}.get(
            "order" if "order" in q else ("password" if "password" in q else "other"), "other")

    generated = evalkit.generate(frontier, inputs, metadata={"model": "frontier"})
    assert generated.ok and generated.total == 2 and generated.succeeded == 2
    assert generated.results[0].output == "track_order"

    # All output formats write.
    for ext in ("json", "jsonl", "csv", "md"):
        path = tmp_path / ("gen." + ext)
        assert generated.save(path) == str(path)
        assert path.exists() and path.stat().st_size > 0
    md = (tmp_path / "gen.md").read_text()
    assert "| name | input | generated output |" in md

    # Reviewer marks one accepted and corrects another; loader promotes both.
    csv_path = tmp_path / "review.csv"
    import csv
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["name", "input", "generated_output", "error", "verified", "corrected", "tags", "metadata"])
        w.writerow(["q1", "Where is my order?", "track_order", "", "yes", "", "orders", ""])
        w.writerow(["q2", "Reset my password", "wrong_label", "", "no", "reset_password", "account", ""])
        w.writerow(["q3", "Unknown thing", "other", "", "no", "", "", ""])
        w.writerow(["q4", "Pending", "other", "", "", "", "", ""])
    reviewed = load_review(csv_path)
    assert [c["name"] for c in reviewed] == ["q1", "q2"]
    assert reviewed[0]["expected"] == "track_order"
    assert reviewed[1]["expected"] == "reset_password"
    assert reviewed[1]["metadata"]["review_source"] == "corrected"

    # Use the promoted golden cases to benchmark a private/internal model.
    def internal(q):
        return "track_order" if "order" in q else "reset_password"

    bench = evaluate(internal, reviewed)
    assert bench.ok

    # JSONL review with corrected/verified fields + error rows.
    review_jsonl = tmp_path / "review.jsonl"
    review_jsonl.write_text("\n".join([
        json.dumps({"name": "a", "input": "q", "output": "x", "verified": True}),
        json.dumps({"name": "b", "input": "q2", "output": None, "error": "boom", "corrected": "fixed"}),
        json.dumps({"name": "c", "input": "q3", "output": "y", "verified": "no"}),
    ]) + "\n")
    promoted = load_review(review_jsonl)
    assert [(c["name"], c["expected"]) for c in promoted] == [("a", "x"), ("b", "fixed")]
    assert promoted[1]["metadata"]["generation_error"] == "boom"

    # Report exports JSONL/CSV/Markdown too.
    report = evaluate(lambda x: x, [{"name": "one", "input": "a", "expected": "a", "tags": ["t"]}])
    for ext in ("jsonl", "csv", "md"):
        path = tmp_path / ("report." + ext)
        assert report.save(path) == str(path)
        assert path.read_text().strip()


def test_cli_eval_concurrency_flag_and_config(tmp_path, capsys):
    target = tmp_path / "classify.py"
    target.write_text("def classify(text):\n    return 'urgent' if 'down' in text else 'normal'\n")
    dataset = tmp_path / "cases.jsonl"
    dataset.write_text("\n".join([
        json.dumps({"name": "a", "input": "down", "expected": "urgent"}),
        json.dumps({"name": "b", "input": "thanks", "expected": "normal"}),
        json.dumps({"name": "c", "input": "down again", "expected": "urgent"}),
    ]))

    # Explicit --concurrency takes the parallel path; results stay correct.
    assert main(["eval", str(target), "--entry", "classify", "--dataset", str(dataset),
                 "--concurrency", "3"]) == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["ok"] is True and payload["passed"] == 3

    # CONFIG["eval"]["concurrency"] declares it without the flag.
    cfg = tmp_path / "classify_cfg.py"
    cfg.write_text("CONFIG = {'eval': {'concurrency': 2}}\n"
                   "def classify(text):\n    return 'urgent' if 'down' in text else 'normal'\n")
    assert main(["eval", str(cfg), "--entry", "classify", "--dataset", str(dataset)]) == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["ok"] is True and payload["passed"] == 3


def test_cli_generate_then_review_then_eval(tmp_path, capsys):
    target = tmp_path / "model.py"
    target.write_text(
        "def frontier(q):\n"
        "    return 'billing' if 'charge' in q else 'general'\n"
        "def internal(q):\n"
        "    return 'billing' if 'charge' in q else 'general'\n"
    )
    questions = tmp_path / "questions.txt"
    questions.write_text("You charged me twice\nHow do I export?\n")
    out = tmp_path / "review.csv"
    assert main(["eval", str(target), "--entry", "frontier", "--inputs", str(questions),
                 "--output", str(out)]) == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["status"] == "generate_done" and payload["total"] == 2

    # Reviewer accepts both generated answers in the CSV.
    import csv
    rows = list(csv.DictReader(out.open(encoding="utf-8")))
    for row in rows:
        row["verified"] = "yes"
    with out.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    assert main(["eval", str(target), "--entry", "internal", "--review", str(out)]) == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["status"] == "eval_done" and payload["ok"] and payload["passed"] == 2


def test_cli_llm_judge_resolves_module_binding_and_rubric_file(tmp_path, capsys):
    target = tmp_path / "judged.py"
    target.write_text(
        "CONFIG = {'models': {'judge': {'provider': 'fake', 'replies': "
        "'[{\"score\": 0.9, \"passed\": true, \"reason\": \"good\"}]'}}}\n"
        "def answer(q):\n"
        "    return 'the answer'\n"
    )
    dataset = tmp_path / "cases.jsonl"
    dataset.write_text(json.dumps({"name": "q", "input": "hello", "expected": "anything"}) + "\n")
    rubric = tmp_path / "rubric.md"
    rubric.write_text("The answer must be helpful.\n")
    assert main(["eval", str(target), "--entry", "answer", "--dataset", str(dataset),
                 "--judge", "llm", "--judge-model", "judge", "--rubric", str(rubric),
                 "--threshold", "0.8"]) == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["ok"] is True and payload["mean_score"] == 0.9


def test_cases_from_events_captures_outputs_and_labels():
    events = [
        {"nodeId": "load", "status": "done", "output": {"id": 1}},
        {"nodeId": "classify", "status": "done", "output": "urgent"},
        {"nodeId": "classify", "status": "running", "output": "partial"},
    ]
    cases = cases_from_events(events, args={"ticket_id": 1})
    assert [c["input"] for c in cases] == [{"ticket_id": 1}] * 2
    assert cases[0]["actual"] == {"id": 1}
    labeled = cases_from_events(events[1:2], args={"t": 1},
                                label=lambda out: out.upper())
    assert labeled == [{"name": "run:classify", "input": {"t": 1},
                        "expected": "URGENT"}]


def test_trajectory_report_and_judge():
    events = [{"nodeId": "plan"}, {"nodeId": "build"}, {"nodeId": "validate"}]
    assert trajectory_report(events, required=["plan", "validate"],
                             forbidden=["deploy"])["passed"]
    assert not trajectory_report(events, required=["validate", "plan"])["passed"]
    assert trajectory_report(events, forbidden=["build"])["forbidden_found"] == ["build"]
    judge = trajectory_judge(required=["plan"], forbidden=["deploy"])
    assert judge(events, None).passed
    assert not judge([{"nodeId": "deploy"}], None).passed


def test_ensemble_judge_majority_all_any():
    ok = lambda a, e: {"passed": True, "score": 1.0, "reason": "ok"}
    bad = lambda a, e: {"passed": False, "score": 0.0, "reason": "no"}
    assert ensemble_judge(ok, ok, bad)("x", "x").passed
    assert not ensemble_judge(ok, bad, bad)("x", "x").passed
    assert ensemble_judge(ok, bad, bad, mode="any")("x", "x").passed
    assert not ensemble_judge(ok, ok, bad, mode="all")("x", "x").passed


def test_elo_tournament_orders_the_better_runner():
    def judge(a, b):
        return {"passed": len(a) >= len(b), "score": 1.0 if len(a) >= len(b) else 0.0}
    runners = {"long": lambda i: "a" * 10, "short": lambda i: "b"}
    result = elo_tournament(runners, [{"input": 1}, {"input": 2}], judge)
    assert result["order"] == ["long", "short"]
    assert result["matches"] == 2
    assert result["ratings"]["long"] > result["ratings"]["short"]
