# Judges

A judge answers the question every eval comes down to: **does this output
count as correct?** It is a plain callable — `judge(actual, expected)` —
returning a `JudgeVerdict(passed, score, reason, confidence)`. Passing
`passed` overrides the threshold; passing only `score` lets the threshold
decide. That is the whole contract, which is why you can swap judges without
touching the rest of an evaluation.

The ladder runs from deterministic to model-judged, and the right rung is the
one that answers your question without more machinery than it needs:

| Judge | Deterministic | Use for |
|---|---|---|
| equality (the default) | yes | exact labels, codes, enum answers |
| `normalized_judge(casefold=True, strip_punctuation=False)` | yes | same answer, different case/whitespace |
| `similarity_judge(threshold=0.8)` | yes | character-level closeness |
| `token_f1_judge(threshold=0.8)` | yes | word-overlap closeness |
| `llm_judge(model, rubric, threshold=0.7)` | no | free-form answers judged against a rubric |
| `pairwise_judge(model, instruction=...)` | no | which of two answers is better (A/B tests) |
| `safety_judge()` | yes | leaks and refusals — see [Guardrails](guardrails.md) |

## Deterministic judges first

If equality (or normalization) answers your question, use it. It is free,
instant, reproducible in CI, and needs no model. Most classification evals
live here:

```python
from circuitflow.evalkit import evaluate, load_cases

report = evaluate(classify_ticket, load_cases("cases.jsonl"))  # equality
```

`similarity_judge` and `token_f1_judge` earn their keep when answers are
free-ish but still comparable ("urgent" vs "this is urgent"). Both return a
scored verdict, so they compose with thresholds.

## LLM judges

`llm_judge` sends `{expected, actual}` plus your rubric to a model and parses
a strict JSON verdict `{score, passed, reason, confidence}`. The model can be
any binding: hosted API, local Ollama, or a CLI coding agent —

```python
CONFIG["models"]["judge"] = {"provider": "openai", "model": "gpt-4o"}

judge = llm_judge("judge", rubric_text, threshold=0.8, config=CONFIG)
report = evaluate(answer, cases, judge=judge)
```

Three properties matter for trust:

- **A malformed reply fails one case, not the run.** The evaluator records it
  as a judge error on that case and continues — you see it in the report.
- **Scores are clamped and `passed` is derived** from `score >= threshold`
  when the model omits it, so a chatty model cannot quietly flip gates.
- **Flakiness is measurable.** `evaluate_repeated` gives pass@k and flake
  rates; run your judge through it before trusting it as a CI gate.

`pairwise_judge` picks A (`actual`) vs B (`expected`) or tie, with
`swap=True` judging both orders to reduce position bias — the right tool for
"which model answers better" comparisons.

## Choosing the judge model

The judge is only as good as its model, and the judge model does not need to
be the model under test. The calibration path in
[Evaluating your agent](evaluating-agents.md) is: score with a strong
frontier model, promote human-reviewed answers to a golden set, then check a
cheaper model (or CLI agent) agrees before switching the gate to it.
`agreement` and `cohens_kappa` quantify judge-vs-human and judge-vs-judge
agreement. Judges inherit the provider's sampling defaults — there is no
temperature knob — so for hard gates prefer deterministic judges and use
`evaluate_repeated` to bound LLM-judge flakiness.

## Testing your judges

`FakeModel` / `{"provider": "fake", "replies": [...]}` is an offline
deterministic model: judge plumbing (JSON parsing, thresholds, verdict
shapes) can be tested without calling any provider — and `.calls` records
what the judge actually sent.

## Scoring the path, not the answer

Some failures are not in the output but in the route: a required approval
skipped, a forbidden tool called, a loop that never ends.
`trajectory_report(events, required=..., forbidden=...)` checks a recorded
event stream against that contract — required steps in order (subsequence
match), forbidden steps absent — and `trajectory_judge(...)` plugs the same
check into `evaluate` when the case's actual is the run's events:

```python
from circuitflow.evalkit import evaluate, trajectory_judge

report = evaluate(run_ticket, cases,
                  judge=trajectory_judge(required=["plan", "build", "validate"]))
```

## From traces to cases

A production failure is evidence with an expiry date unless it becomes a
case. `cases_from_events(events, args=run_args)` turns a recorded run's
node events into cases — each holding what the agent actually did in
`actual` — so recorded outputs can be scored by a judge directly, or
promoted through `generate`/`load_review` once a human confirms the
expected answer; `label=` fills `expected` from a trusted source in one
pass. With `@schedule` this is the whole online-eval loop without a
platform: sample recent runs, score them with the same judges as offline,
feed failures back as cases.

## Ensembles and tournaments

A high-stakes gate should not rest on one judge: `ensemble_judge(j1, j2,
..., mode="majority"|"all"|"any")` votes, averages the scores, and keeps
every judge's reason so dissent stays visible. For model comparison,
`elo_tournament(runners, cases, judge)` runs a round-robin arena over
named runners and returns Elo ratings — pairwise comparisons on the same
inputs, both orders combined.

## Evaluator cards

A judge that gates without calibration is a vibe with a number on it.
Give every judge a card — what it measures, its known limitations, its
calibration status (`cohens_kappa`/`agreement` against human labels with a
lower bound, last checked) — and read the card before the judge gates
anything. The cards live beside the rubrics, in the repo.

## Where to go next

- [Evals](evals.md) — the full evaluation reference (datasets, reports, CLI)
- [Evaluating your agent](evaluating-agents.md) — the dataset walkthrough
- [Guardrails](guardrails.md) — safety judges and blocking validators
- [API Reference — Evals](api-evals.md) — every signature
