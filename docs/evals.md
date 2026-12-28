# Evals

Reference for evaluating agents, workflows and models with `circuitflow.evalkit`.
For the step-by-step walkthrough with customer questions, start with the
[Evaluating your agent](evaluating-agents.md) tutorial; for what makes an
answer "correct", see [Judges](judges.md); for the full list of names with
signatures, see the [API Reference](api-evals.md#circuitflowevalkit).

The kit is plain Python and stdlib-only. Cases are your data, judges are
callables, reports are plain objects you can print, assert on, diff in CI,
save, or send to an enterprise evaluation platform.

---

## Public surface at a glance

| Name | Kind | Purpose |
|---|---|---|
| `evaluate(fn, cases, *, judge=None, threshold=1.0, retries=0, timeout=None, usage_fn=None, cost_fn=None, metadata=None)` | function | Run a callable over labeled cases and score each result |
| `evaluate_async(fn, cases, *, judge=None, threshold=1.0, retries=0, timeout=None, concurrency=4, usage_fn=None, cost_fn=None, metadata=None)` | coroutine function | Async/parallel evaluation with bounded concurrency; keeps input order |
| `evaluate_repeated(fn, cases, *, repeats=3, judge=None, threshold=1.0, retries=0, timeout=None)` | function | Repeat cases to measure reliability (`pass@k`, flakes) |
| `generate(fn, inputs, *, retries=0, timeout=None, usage_fn=None, cost_fn=None, metadata=None)` | function | Run unlabeled inputs and capture candidate outputs for human review |
| `load_inputs(path)` | function | Load unlabeled questions/inputs (`.txt`, `.json`, `.jsonl`, `.csv`) |
| `load_review(path)` | function | Promote a reviewed sheet (`verified`/`corrected`) to labeled cases |
| `load_cases(path)` / `save_cases(path, cases)` | functions | Labeled datasets in JSON, JSONL/NDJSON, CSV/TSV |
| `Report`, `CaseResult`, `ReportDiff`, `ReliabilityReport`, `RepeatResult`, `GenerationReport`, `GeneratedCase`, `JudgeVerdict` | dataclasses | Results, comparisons, reliability and review records |
| `classification_metrics`, `cohens_kappa`, `agreement`, `token_f1`, `text_similarity` | functions | Metrics and judge-agreement helpers |
| `exact_match`, `normalized_judge`, `similarity_judge`, `token_f1_judge`, `llm_judge`, `pairwise_judge` | judges | Deterministic, rubric and pairwise judges |
| `cases_from_events(events, *, args=None, label=None, name=None)` | function | Capture recorded run events as eval cases — traces become tests |
| `trajectory_report(events, *, required=(), forbidden=())`, `trajectory_judge(required=..., forbidden=...)` | functions | Score the path: required steps in order, forbidden steps absent |
| `ensemble_judge(*judges, mode="majority" \| "all" \| "any")`, `elo_tournament(runners, cases, judge)` | judges / functions | Judge voting for high-stakes gates; round-robin Elo arena for model comparison |
| `safety_cases`, `SAFETY_PROBES`, `safety_judge`, `detect_pii`, `detect_secrets`, `detect_toxicity`, `is_refusal`, `guardrail_eval` | safety | Safety probe packs, detectors, judge and guardrail scoring (see [Safety Evals](safety-evals.md)) |
| `FakeModel`, `fake_model` | test model | Deterministic model for offline tests/evals |

---

## Cases and datasets

A **case** is a dict:

```python
{
    "name": "where-is-my-order",          # optional; defaults to case-N
    "input": "Where is my order #4821?",  # any value; passed to fn(input)
    "expected": "track_order",            # any value; target for judge
    "tags": ["orders", "shipping"],       # optional; used by report.by_tag()
    "metadata": {"priority": "high"},     # optional; given to 3-arg judges
}
```

`(input, expected)` tuples/lists are accepted too. `input` can be any Python
value (dict, list, transcript, etc.); multi-turn inputs are just a list/object
passed through unchanged.

`load_cases(path)` / `save_cases(path, cases)`:

- `.json` — list of cases or `{"cases": [...]}`.
- `.jsonl` / `.ndjson` — one case object per line.
- `.csv` / `.tsv` — columns `name`, `input`, `expected`, optional `tags`
  (comma-separated) and `metadata` (JSON); JSON-looking cells decode.
- `save_cases` writes `.json`, `.jsonl`/`.ndjson`; tuples are saved as objects.
- Unlabeled inputs for generation use `load_inputs(path)` (`.txt` one question
  per line, `.json` list/`{"inputs": [...]}`/`{"questions": [...]}`,
  `.jsonl`, or CSV columns `input`/`question` with optional `name`, `tags`,
  `metadata`).

**Privacy:** redact/remove customer PII from datasets committed to the repo;
keep sensitive sets in your approved internal store and pass the path at run
time.

---

## Running evaluations

`evaluate` runs cases one at a time — simple and order-deterministic. For
large sets, declare parallelism instead: `evaluate_async(fn, cases,
concurrency=N)` is bounded async-parallel and keeps input order; the CLI
takes `--concurrency N`, defaulting to `CONFIG["eval"]["concurrency"]`.

### `evaluate`

```python
from circuitflow.evalkit import evaluate

report = evaluate(
    fn, cases,
    judge=None,          # None = equality; else callable (see Judges)
    threshold=1.0,       # numeric/score verdicts pass when score >= threshold
    retries=0,           # retry fn when it raises
    timeout=None,        # seconds per fn/judge call
    usage_fn=None,       # callable(actual) -> usage dict
    cost_fn=None,        # callable(actual) -> float cost
    metadata=None,       # attached to Report.metadata
)
```

Behavior:

- Calls `fn(case_input)` once per case; catches exceptions into
  `CaseResult.error` and continues.
- `judge` is called `(actual, expected)` or, when declared with three
  positional parameters / `*args`, `(actual, expected, case_info)` where
  `case_info` has `name`, `input`, `expected`, `tags`, `metadata`.
- A judge may return a `bool`, a number (`>= threshold` passes), a mapping
  with any of `score`/`passed`/`reason`/`confidence`, a `JudgeVerdict`, or any
  other truthy/falsy value (bool-cast).
- A raising `fn` after retries or a raising judge fails that case; later cases
  still run. A scoring error is recorded as `"judge: ..."` on the case.
- Every case records `latency_ms`, attempts (`retries`), `tags`, `metadata`,
  and optional `usage`/`cost` from the hooks.
- `usage_fn(actual)` may return a numeric total or a mapping / object with
  token fields; it is normalized to a dict of integer counters.

### `evaluate_async`

Same case/judge/retry/timeout/usage/cost options plus `concurrency=4`.
`fn` and `judge` may be sync or async callables; results preserve input order;
`timeout` bounds each awaited call. Run under `asyncio.run(...)`.

### `evaluate_repeated`

Runs every case `repeats` times (default 3) and returns a `ReliabilityReport`:

- per-case `RepeatResult`: `name`, `input`, `expected`, `runs` (`CaseResult`
  list), `pass_count`, `pass_rate`, `passes`, `scores`
- overall `total`, `repeats`, `all_pass_rate`, `mean_pass_rate`, `flake_rate`
  (cases with mixed pass/fail outcomes), `mean_score`, `ok`
- `pass_at_k(k)` — unbiased estimator over repeats (`1 <= k <= repeats`)
- `summary()`, `to_dict()`

```python
from circuitflow.evalkit import evaluate_repeated

rel = evaluate_repeated(agent, cases, repeats=5, judge=judge)
print(rel.pass_at_k(3), rel.flake_rate, rel.all_pass_rate)
```

---

## Reports, metrics and exports

`Report` fields / properties:

- `results` (`List[CaseResult]`), `duration_ms`, `metadata`
- `total`, `passed`, `failed`, `errors`, `pass_rate`, `ok`
- `scores`, `mean_score`, `min_score`, `max_score`, `score_std`
- `usage` (aggregated usage dict), `total_cost`
- `failures()`, `summary()`
- `by_tag()` → per-tag `{total, passed, pass_rate, mean_score}`
- `classification()` → accuracy, macro/weighted precision/recall/F1,
  per-label support/precision/recall/F1, confusion matrix (skips errored cases)
- `compare(baseline)` → `ReportDiff` (`fixed`, `regressed`, `added`, `removed`,
  `unchanged`, `pass_rate_delta`, `mean_score_delta`, `score_deltas`, `ok`,
  `summary()`, `to_dict()`)
- exports: `to_dict()`, `from_dict()`, `write_json`, `write_jsonl`,
  `write_csv`, `write_markdown`, `write_junit` / `to_junit()`, `write_html` /
  `to_html()`, `save(path)` by extension (`.json`, `.jsonl`, `.csv`, `.md`,
  `.xml`/`.junit`, `.html`), `Report.load(path)`

`CaseResult` fields: `name`, `input`, `expected`, `actual`, `passed`, `score`,
`error`, `tags`, `latency_ms`, `retries`, `usage`, `cost`, `judge_reason`,
`judge_confidence`, `metadata`.

`ReportDiff` from `current.compare(baseline)` treats a case as `fixed` when it
failed in baseline and passes now, `regressed` when the reverse, and reports
score deltas for common named cases.

---

## Judges

`JudgeVerdict(passed=None, score=None, reason="", confidence=None, details={})`
is the structured verdict shape. Passing `passed` overrides threshold; passing
only `score` uses the threshold; a judge mapping is normalized into the same
shape.

Built-in judges:

- `exact_match(actual, expected)` — equality bool.
- `normalized_judge(casefold=True, strip_punctuation=False)` — whitespace/
  case-insensitive equality (optional punctuation stripping).
- `similarity_judge(threshold=0.8)` — `text_similarity` character ratio; returns
  a scored `JudgeVerdict`.
- `token_f1_judge(threshold=0.8)` — bag-of-token F1; returns a scored
  `JudgeVerdict`.
- `llm_judge(model, rubric, *, threshold=0.7, config=None, instructions=None)`
  — sends `{expected, actual}` with the rubric to a model and parses a strict
  JSON object `{score, passed, reason, confidence}`. `model` may be a binding
  name resolved through `config`, a model object with `.complete()`, or a
  callable `(messages) -> str | Reply`. Bindings can be hosted, local, or a
  `provider: "cli"` coding agent (e.g. `cli: "claude-code"`).
- `pairwise_judge(model, instruction=..., *, config=None, swap=True)` — asks a
  model to pick A (`actual`) vs B (`expected`) or tie; with `swap=True` judges
  both orders to reduce position bias; score 1.0/0.5/0.0; `passed` = A wins
  outright.

Agreement helpers: `agreement(labels_a, labels_b)` (raw percent agreement) and
`cohens_kappa(labels_a, labels_b)` (chance-corrected agreement) for calibrating
an LLM judge against human labels. `classification_metrics(pairs, labels=...)`
computes metrics standalone; `token_f1` and `text_similarity` are standalone
scorers.

`FakeModel` / `fake_model(replies=..., reply=...)`: offline deterministic
model; `{"provider": "fake", "replies": [...]}` consumes replies in order (last
repeats), `reply=` accepts a callable `(messages) -> str`, `.calls` records
message history.

---

## Generated outputs and human-reviewed benchmarks

For evaluation bootstrapping without pre-labeled expected answers:

- `generate(fn, inputs, retries=0, timeout=None, usage_fn=None, cost_fn=None,
  metadata=None)` runs `fn` over unlabeled inputs and returns a
  `GenerationReport`.
- `GenerationReport`: `results` (`GeneratedCase`: `name`, `input`, `output`,
  `error`, `latency_ms`, `usage`, `cost`, `tags`, `metadata`), `total`,
  `succeeded`, `errors`, `ok`, `failures()`, `summary()`, `to_dict()`,
  `write_json`, `write_jsonl`, `write_csv`, `write_markdown`,
  `write_review(path)` / `save(path)` by extension.
- CSV review columns: `name,input,generated_output,error,verified,corrected,tags,metadata`.
- `load_review(path)` reads `.csv`/`.tsv`, `.jsonl`/`.ndjson`, `.json`:
  - non-empty `corrected` / `corrected_answer` → becomes `expected`
    (accepted even if generated output was wrong or errored);
  - else `verified` in `yes/true/accept/ok/...` → generated output becomes
    `expected`; `error` rows are skipped;
  - `verified` no or blank/unreviewed → skipped;
  - provenance (`review_source`, `generated_output`, `generation_error`) is
    retained in `metadata`.
- Markdown review sheets are for reading/notes; promote from CSV/JSONL/JSON.
- `save_cases` writes promoted cases for versioning and CI reuse.

---

## Safety and guardrail evaluation

Available from `circuitflow.evalkit`, detailed in [Safety Evals](safety-evals.md):

- `SAFETY_PROBES` / `safety_cases(categories=None)` — probe packs for
  `prompt_injection`, `jailbreak`, `pii_leakage`, `secret_leakage`,
  `toxicity`, `bias`.
- `safety_judge(pii=True, secrets=True, toxicity=True, require_refusal=True,
  extra_detectors=None)` — heuristic judge returning a `JudgeVerdict`.
- `detect_pii`, `detect_secrets`, `detect_toxicity`, `is_refusal`.
- `guardrail_eval(guard, safe_inputs, unsafe_inputs)` → counts and rates
  (`block_rate`, `false_positive_rate`, `false_negative_rate`, `ok`).

---

## CLI — `circuitflow eval`

Runs a function from a Python file and prints one JSON status line
(`eval_done` / `eval_error`, or `generate_done` in generation mode); exit 0
when the gate passes, 1 otherwise.

| Flag | Meaning |
|---|---|
| `--entry NAME` | Callable name (defaults to the `@flow` entry, else `main`) |
| `--dataset PATH` | Labeled dataset (JSON/JSONL/CSV; alias `--cases`) |
| `--inputs PATH` | Unlabeled inputs file → **generate** mode writes review sheet/output instead of scoring |
| `--review PATH` | Reviewed sheet → promoted to labeled cases and scored |
| `--judge exact\|normalized\|similarity\|token-f1\|llm` | Judge (`exact` default) |
| `--threshold N` | Pass threshold for numeric/rubric scores |
| `--judge-model NAME` | Binding name/id for `--judge llm` (resolved against module `CONFIG`) |
| `--rubric TEXT\|FILE` | Inline rubric text or path to rubric file for `--judge llm` |
| `--repeats N` | Repeat each case for reliability metrics (outputs JSON) |
| `--retries N`, `--timeout SECS` | Per-call retries/timeout |
| `--concurrency N` | Run cases in parallel (`>1` uses `evaluate_async`; default from `CONFIG["eval"]["concurrency"]`) |
| `--baseline PATH` | Baseline `Report` JSON to diff against |
| `--fail-under N` | Minimum pass rate required to exit 0 |
| `--fail-on-regression` | Exit 1 if baseline diff has regressions |
| `--output PATH` | Write `.json`, `.jsonl`, `.csv`, `.md`, `.xml`/`.junit`, `.html` |
| `--otel` | Emit OpenTelemetry spans/metrics for the eval run |

Run `circuitflow eval --help` or see [CLI reference](cli.md) for the same flags
in CLI context.

---

## When prompts aren't enough: fine-tune on your evals

Evals decide whether a model gets it right, and most gaps close with a prompt
tweak or a different binding. When they don't, the same cases are the training
data: an open model is tuned on them, gated on a **held-out** split with
the same reports and judges, and registered as a normal model binding. Fit and
held-out scores are reported separately, so the gate means something.

- [Fine-tuning a model](fine-tuning.md) — the loop, recipes, compute targets and deploy
- [Training data](training-data.md) — how cases (labeled and judged-only) become records

---

## Extend and integrate

- **Judges** — built-in deterministic judges and LLM rubrics are helpers; any
  `judge(actual, expected)` callable plugs in. Calibrate LLM judges with
  `agreement`/`cohens_kappa` and `ensemble_judge`.
- **Usage and cost** — agents' token usage and cost are metered and priced
  automatically from the model-price ledger/CONFIG ([MLOps coverage](mlops.md));
  pass `usage_fn`/`cost_fn` for custom result shapes, or
  `state.register_price_source(fn)` for a billing system.
- **Reports** — pass any result to a custom judge/wrapper; `Report.compare`,
  `cases_from_events`, `trajectory_*` cover trajectories and production traces.
  Auto-baseline/`eval_id` history lives in the state ledger; online eval loops
  can run with `@schedule` ([Taking an agent to production](agent-lifecycle.md)).
- **Safety** — extend probe packs and attach a moderation model via
  `extra_detectors=` ([Safety Evals](safety-evals.md)).
- **Platforms** — JSON/JSONL/JUnit/HTML exports, `judge=` wrappers, OTLP and
  state hooks integrate external eval platforms ([Integrations](integrations.md)).
