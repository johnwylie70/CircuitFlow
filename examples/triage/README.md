# Support triage — prototype to production example

The running example used by the evaluation, observability and production
guides. It routes a customer question to one label, with a deterministic
`fake` model binding so everything runs offline.

## Files

- `triage.py` — the `@agent` workflow and `CONFIG` (swap the fake binding for a
  real model when you have credentials).
- `customer-questions.jsonl` — a small labeled dataset of customer questions with expected labels and tags.
- `new-questions.txt` — unlabeled customer questions for generating a review sheet.
- `customer-answer-rubric.md` — rubric template for free-form customer replies.
- `baseline.json` — the saved baseline report for CI comparison.
- `evals.yml` — copyable CI workflow running the eval with a baseline gate.

## Run it

```bash
python examples/triage/triage.py
```

## Evaluate it (offline, no key)

```bash
circuitflow eval examples/triage/triage.py \
  --entry route_customer_question \
  --dataset examples/triage/customer-questions.jsonl \
  --output examples/triage/baseline.json \
  --fail-under 1.0

# next change: compare against the baseline and fail CI on regressions
circuitflow eval examples/triage/triage.py \
  --entry route_customer_question \
  --dataset examples/triage/customer-questions.jsonl \
  --baseline examples/triage/baseline.json \
  --fail-on-regression --output examples/triage/reports/latest.xml
```

## Build a golden set: frontier model → human review → internal benchmark

1. Run a frontier model on unlabeled questions and write a review sheet in
   your preferred format (`.csv`, `.jsonl`, `.json`, `.md` by extension):

   ```bash
   circuitflow eval examples/triage/triage.py \
     --entry route_customer_question \
     --inputs examples/triage/new-questions.txt \
     --output examples/triage/reports/frontier-review.csv
   ```

2. A reviewer marks `verified` (`yes`/`no`) and fills `corrected` where the
   generated answer is wrong (CSV/JSONL/JSON).
3. Benchmark the internal/private model against the reviewed answers:

   ```bash
   circuitflow eval examples/triage/triage.py \
     --entry route_customer_question \
     --review examples/triage/reports/frontier-review.csv \
     --output examples/triage/reports/internal-model.json
   ```

In Python: `generate(...)` → `GenerationReport.save(...)` → `load_review(...)` →
`evaluate(internal_model, reviewed_cases)`. See
[Evaluating your agent](../../docs/evals.md) for the full walkthrough.

## See a trace in the terminal

```bash
pip install "circuitflow[otel]"
CIRCUITFLOW_OTEL=console python examples/triage/triage.py
```

To send the same spans to an OTLP collector/backend instead:

```bash
CIRCUITFLOW_OTEL=http://localhost:4318 python examples/triage/triage.py
```

## In Circuitry Studio (optional)

Open `triage.py` in Circuitry Studio to see/edit it as a workflow beside the
Python, run it on the canvas and try different models in the editor — then
come back to the commands above to turn those examples into repeatable evals
and production monitoring. See [Evaluating models and agents](../../docs/evals.md)
and [Taking an agent to production](../../docs/agent-lifecycle.md).
