"""The scorecard gate: compare tuned predictions against base on held-out cases.

Predictors are plain callables ``predict(record) -> str``. Provide your own
(calling a served model, a local backend, or a fake in tests), or use
``http_predictor`` to call any OpenAI-compatible chat endpoint.
"""

from __future__ import annotations

import json
import re
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

Predictor = Callable[[Mapping[str, Any]], str]
Judge = Callable[[str, str], Any]


@dataclass
class EvalScore:
    n: int = 0
    passed: int = 0

    @property
    def pass_rate(self) -> float:
        return (self.passed / self.n) if self.n else 0.0

    def as_dict(self) -> Dict[str, Any]:
        return {"n": self.n, "passed": self.passed, "pass_rate": round(self.pass_rate, 4)}


@dataclass
class ScoreCard:
    base: EvalScore = field(default_factory=EvalScore)
    tuned: EvalScore = field(default_factory=EvalScore)
    fit: EvalScore = field(default_factory=EvalScore)
    margin: float = 0.0
    promoted: bool = False

    def as_dict(self) -> Dict[str, Any]:
        return {
            "base": self.base.as_dict(),
            "tuned": self.tuned.as_dict(),
            "fit": self.fit.as_dict(),
            "margin": self.margin,
            "promoted": self.promoted,
        }

    def __str__(self) -> str:
        lines = [
            "scorecard · held-out n=%d  base %.2f -> tuned %.2f  (margin %.2f)  %s"
            % (self.tuned.n, self.base.pass_rate, self.tuned.pass_rate, self.margin,
               "PROMOTE" if self.promoted else "hold")
        ]
        if self.fit.n:
            lines.append("  fit: n=%d  pass %.2f  (trained-on cases — not evidence)" % (self.fit.n, self.fit.pass_rate))
        return "\n".join(lines)


def _normalize(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text)).strip().lower()


def evaluable(record: Mapping[str, Any]) -> bool:
    """Completion records can be scored directly against their target."""
    return record.get("kind") == "completion" and isinstance(record.get("target"), str)


def _judge_passes(result: Any) -> bool:
    """A judge may return bool, a JudgeVerdict-like (.passed), or a mapping."""
    if isinstance(result, Mapping):
        if "passed" in result:
            return bool(result["passed"])
        if "score" in result:
            return float(result["score"]) >= 1.0
        return bool(result)
    if hasattr(result, "passed"):
        return bool(getattr(result, "passed"))
    return bool(result)


def predict_exact(
    records: Sequence[Mapping[str, Any]],
    predictor: Predictor,
    judge: Optional[Judge] = None,
) -> EvalScore:
    """Score predictions on completion records.

    Without ``judge`` this is a whitespace/case-normalised exact match against
    ``target``. Pass ``judge(actual, expected)`` (for example an ``evalkit``
    judge such as ``similarity_judge(0.8)`` or ``llm_judge(...)``) for fuzzy or
    rubric scoring; a truthy / passing verdict counts as a pass.
    """
    score = EvalScore()
    for record in records:
        if not evaluable(record):
            continue
        score.n += 1
        try:
            predicted = predictor(record)
        except Exception:
            continue
        if judge is None:
            passed = _normalize(predicted) == _normalize(record["target"])
        else:
            try:
                passed = _judge_passes(judge(str(predicted), str(record["target"])))
            except Exception:
                passed = False
        if passed:
            score.passed += 1
    return score


def scorecard(
    train_records: Sequence[Mapping[str, Any]],
    holdout_records: Sequence[Mapping[str, Any]],
    tuned_predictor: Predictor,
    base_predictor: Optional[Predictor] = None,
    *,
    margin: float = 0.0,
    judge: Optional[Judge] = None,
) -> ScoreCard:
    """Score tuned (and optionally base) on holdout, plus tuned on fit."""
    holdout = [r for r in holdout_records if evaluable(r)]
    train = [r for r in train_records if evaluable(r)]
    tuned = predict_exact(holdout, tuned_predictor, judge=judge)
    base = predict_exact(holdout, base_predictor, judge=judge) if base_predictor is not None else EvalScore()
    fit = predict_exact(train, tuned_predictor, judge=judge) if train else EvalScore()
    promoted = bool(tuned.n and tuned.pass_rate > base.pass_rate + margin + 1e-9)
    return ScoreCard(base=base, tuned=tuned, fit=fit, margin=margin, promoted=promoted)


def messages_for(record: Mapping[str, Any]) -> List[Dict[str, str]]:
    """The chat messages for a completion record (prompt side)."""
    messages: List[Dict[str, str]] = []
    for message in record.get("context") or []:
        messages.append({"role": str(message.get("role") or "user"), "content": str(message.get("content") or "")})
    return messages


def http_predictor(
    base_url: str,
    model: str,
    *,
    api_key: Optional[str] = None,
    timeout: float = 60.0,
    temperature: float = 0.0,
    max_tokens: int = 256,
) -> Predictor:
    """Call any OpenAI-compatible ``/chat/completions`` endpoint."""
    url = base_url.rstrip("/")
    if not url.endswith("/chat/completions"):
        url = url + ("/v1/chat/completions" if not url.endswith("/v1") else "/chat/completions")

    def predict(record: Mapping[str, Any]) -> str:
        body = json.dumps({
            "model": model,
            "messages": messages_for(record),
            "temperature": temperature,
            "max_tokens": int(max_tokens),
        }).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = "Bearer " + api_key
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        return str(payload["choices"][0]["message"].get("content") or "")

    return predict
