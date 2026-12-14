"""Testing and evaluating — fake models and a small case runner.

Two halves, both plain Python:

- `FakeModel` (`provider: "fake"` in CONFIG): a deterministic model for
 tests, so flow tests never need a credential or a network call. Swap
  the binding, keep the flow file:

      CONFIG = {"models": {"fast": {"provider": "fake", "replies": ["urgent"]}}}

- `evaluate(fn, cases)`: run a function (a step, a flow) over cases-as-
  data and report per-case verdicts. The judge defaults to equality;
  pass `judge=` for semantic scoring (a second model, a rubric, …):

      report = evaluate(classify, [
          {"input": "checkout is down", "expected": "urgent"},
          {"input": "thanks!", "expected": "normal"},
      ], judge=lambda actual, expected: actual == expected)
      print(report.summary())          # 2/2 passed
      assert report.passed == report.total

Nothing here is hosted or gated: cases are your data, the judge is your
callable, the report is a plain object you can print, assert on, or
feed to your own CI.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple, Union

from .models.fake import FakeModel

CaseLike = Union[Dict[str, Any], Tuple[Any, Any], List[Any]]


@dataclass
class CaseResult:
    name: str
    input: Any
    expected: Any
    actual: Any = None
    passed: bool = False
    score: Optional[float] = None
    error: Optional[str] = None


@dataclass
class Report:
    results: List[CaseResult] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def passed(self) -> int:
        return sum(1 for r in self.results if r.passed)

    @property
    def pass_rate(self) -> float:
        return (self.passed / self.total) if self.total else 0.0

    @property
    def ok(self) -> bool:
        return self.total > 0 and self.passed == self.total

    def failures(self) -> List[CaseResult]:
        return [r for r in self.results if not r.passed]

    def summary(self) -> str:
        lines = ["%d/%d passed" % (self.passed, self.total)]
        for result in self.failures():
            if result.error:
                lines.append("  FAIL %s: %s" % (result.name, result.error))
            else:
                lines.append("  FAIL %s: expected %r, got %r"
                             % (result.name, result.expected, result.actual))
        return "\n".join(lines)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "total": self.total, "passed": self.passed,
            "pass_rate": self.pass_rate,
            "results": [
                {"name": r.name, "input": r.input, "expected": r.expected,
                 "actual": r.actual, "passed": r.passed, "score": r.score,
                 "error": r.error}
                for r in self.results
            ],
        }


def _normalise_case(case: CaseLike, index: int) -> Tuple[str, Any, Any]:
    if isinstance(case, dict):
        name = str(case.get("name") or "case-%d" % (index + 1))
        return name, case.get("input"), case.get("expected")
    if isinstance(case, (tuple, list)) and len(case) == 2:
        return "case-%d" % (index + 1), case[0], case[1]
    raise ValueError(
        "eval case %d must be {'input':…, 'expected':…} or (input, expected); got %r"
        % (index + 1, case))


def evaluate(fn: Callable[[Any], Any], cases: Iterable[CaseLike], *,
             judge: Optional[Callable[[Any, Any], Any]] = None) -> Report:
    """Run `fn(input)` over each case and judge the output.

    `judge(actual, expected)` returns a bool (verdict) or a number
    (score; >= 1.0 passes, so 0..1 rubric scores work). Without a judge,
    equality decides. A raising `fn` or `judge` fails that case with the
    error recorded — the run continues."""
    report = Report()
    for index, case in enumerate(cases):
        name, case_input, expected = _normalise_case(case, index)
        result = CaseResult(name=name, input=case_input, expected=expected)
        try:
            result.actual = fn(case_input)
        except Exception as exc:
            result.error = "%s: %s" % (type(exc).__name__, exc)
            report.results.append(result)
            continue
        try:
            verdict = (result.actual == expected) if judge is None else judge(result.actual, expected)
        except Exception as exc:
            result.error = "judge: %s: %s" % (type(exc).__name__, exc)
            report.results.append(result)
            continue
        if isinstance(verdict, bool):
            result.passed = verdict
            result.score = 1.0 if verdict else 0.0
        elif isinstance(verdict, (int, float)):
            result.score = float(verdict)
            result.passed = float(verdict) >= 1.0
        else:
            result.passed = bool(verdict)
        report.results.append(result)
    return report


def fake_model(replies: Any = (), *, reply: Any = None) -> FakeModel:
    """A FakeModel by hand (registry bindings construct their own)."""
    return FakeModel(replies, reply=reply)


__all__ = ["evaluate", "Report", "CaseResult", "FakeModel", "fake_model"]
