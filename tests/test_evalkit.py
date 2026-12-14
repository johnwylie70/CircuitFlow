"""Testing/evaluating: fake-model binding + case runner."""

from __future__ import annotations

from circuitflow import models
from circuitflow.evalkit import evaluate, fake_model


def test_fake_provider_binding():
    config = {"models": {"fast": {"provider": "fake",
                                  "replies": ["urgent", "normal"]}}}
    model = models.make("fast", config)
    reply = model.complete([{"role": "user", "content": "hi"}])
    assert reply.text == "urgent"
    assert model.complete([{"role": "user", "content": "again"}]).text == "normal"
    # Last reply repeats rather than raising.
    assert model.complete([{"role": "user", "content": "third"}]).text == "normal"
    assert len(model.calls) == 3


def test_fake_callable_reply_is_content_dependent():
    model = fake_model(reply=lambda messages: "urgent" if "down" in messages[-1]["content"] else "normal")
    assert model.complete([{"role": "user", "content": "checkout is down"}]).text == "urgent"
    assert model.complete([{"role": "user", "content": "thanks"}]).text == "normal"


def test_evaluate_equality_and_summary():
    def classify(text):
        return "urgent" if "down" in text else "normal"

    report = evaluate(classify, [
        {"input": "checkout is down", "expected": "urgent"},
        ("thanks!", "normal"),
        {"name": "billing-q", "input": "refund please", "expected": "urgent"},
    ])
    assert (report.passed, report.total) == (2, 3)
    assert report.pass_rate == 2 / 3
    assert not report.ok
    assert report.failures()[0].name == "billing-q"
    assert "2/3 passed" in report.summary()
    assert "billing-q" in report.summary()


def test_evaluate_judge_bool_and_score():
    report = evaluate(lambda x: x.upper(), [("a", "A"), ("b", "B")],
                      judge=lambda actual, expected: actual == expected)
    assert report.ok

    scored = evaluate(lambda x: x, [("a", "a")], judge=lambda a, e: 0.5)
    assert scored.passed == 0 and scored.results[0].score == 0.5


def test_evaluate_fn_error_fails_case_not_run():
    def broken(text):
        raise ValueError("nope")

    report = evaluate(broken, [{"input": "x", "expected": "y"}])
    assert report.passed == 0
    assert report.results[0].error == "ValueError: nope"


def test_agent_step_against_fake_model():
    # The whole point: a flow step runs in tests with no credential.
    from circuitflow import agent

    @agent(model="fast")
    def classify(ticket: str) -> str:
        """Classify: urgent or normal."""

    config = {"models": {"fast": {"provider": "fake", "replies": ["urgent"]}}}
    models.configure(config)
    try:
        report = evaluate(classify, [{"input": "checkout is down", "expected": "urgent"}])
        assert report.ok
    finally:
        models.configure({})
