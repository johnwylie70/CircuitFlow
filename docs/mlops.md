# MLOps coverage

**MLOps is built in, and nothing is locked in.** You do not have to maintain an
experiments spreadsheet or remember every iteration: Cogerra records the
version, eval, cost and promotion as a side effect of the calls you already
make — in a local SQLite ledger with **zero setup** — and every default is a
small hook for the system you already run.

New here? Start with the hands-on [improvement loop](improvement-loop.md)
tutorial; this page is the coverage reference for what is recorded, how it is
inspected, and where to plug in your own systems.

```text
 evals ──► data ──► fine-tune ──► scorecard ──► package/version ──► promote ──► @agent(model="name@prod")
   │                                                                    │
   └──────────────── eval history · auto baseline · auto cost ◄─────────┘
```

## What is automatic

| Stage | You write | Cogerra records |
|---|---|---|
| Evaluate | `evaluate(agent, cases)` or `cogerra eval ...` | Eval run, pass rate, usage, cost, auto-baseline delta in the ledger |
| Train / finish | `job.build()` / `job.run()` | Job bundle (`job.json`, data card, report, scorecard) in `.cogerra/finetune/<name>/` |
| Package | `job.package(...)` | Immutable model version: content hash, manifest path, binding entry, scorecard, lineage |
| Promote | `job.promote("prod")` or `cogerra models promote ...` | Alias pointer + who/when/why history; rollback target kept |
| Serve / bind | `@agent(model="name@prod")` or `name@2` | Exact version resolution shown by `models show`/`models list` |

The ledger lives at **`.cogerra/state.db`** (standard-library `sqlite3`;
override with `COGERRA_STATE_DB`, disable with `COGERRA_STATE=off`).
It is an **index and ledger, not the artifact store**: weights, `manifest.json`,
scorecards, data cards and lineage stay in portable files and git — deleting
the database never loses the model or its scorecard. Export first if you want
to keep the local eval/promotion history (`cogerra state export`). Plain
`python flow.py` stays silent; recording failures warn and never break a run.

## Model versions and promotion

`job.package(...)` registers a version automatically and returns it in the
result (`model_version`, `model_hash`):

```python
from cogerra_finetune import fine_tune

job = fine_tune("support-triage", "evals/support.csv", recipe="sft")
job.plan()
job.run()
job.evaluate()                       # held-out scorecard
pkg = job.package(target="ollama")   # registers e.g. support-triage@1
job.promote("prod", by="alice", note="first release")
```

Use a versioned binding like any other model binding:

```python
from cogerra import agent

@agent(model="support-triage@prod")
def route(question: str) -> str:
    """Route the customer question to exactly one label."""
```

`@prod` is convenience; `name@2` pins an exact version for CI or reproducible
runs. Alias and version resolution use the same small `StateStore` protocol as
everything else, so `@agent(model="name@prod")` works locally with zero setup.

```bash
cogerra models list
cogerra models show support-triage@2
cogerra models promote support-triage@2 --to prod --by alice --note "v2 passes gate"
cogerra models history support-triage
cogerra models rollback support-triage --to prod --by bob --note "regression"
```

Promotion keeps the previous version as the rollback target; promotion and
rollback events are recorded with `by`, `note` and timestamp. The same
commands exist on the fine-tune CLI for a bundle:

```bash
cogerra finetune promote .cogerra/finetune/support-triage --to prod --by alice
cogerra finetune rollback .cogerra/finetune/support-triage --to prod
```

## Pricing and automatic eval cost

A bundled price table ships in the package and is seeded into the ledger on
first use. It holds **estimates** with an effective date; override a model
locally or per project:

```bash
cogerra pricing list
cogerra pricing show gpt-4o-mini
cogerra pricing set acme/internal-7b --input 0.20 --output 0.60 \
  --source "2026 rate card" --effective-date 2026-01-01
```

```python
CONFIG = {
    "pricing": {
        "gpt-4o-mini": {"input": 0.15, "output": 0.60},   # per million tokens
    },
}
```

When an evaluated agent calls a model, its usage is metered and priced from
the ledger/CONFIG table, so `evaluate(...)` fills `report.usage` and
`report.total_cost` without a `cost_fn`. A model with no price row leaves cost
**unknown (`None`), never silent zero**, and logs a one-time warning naming
the model and the fix. For a dynamic billing system, register a source:

```python
from cogerra import state

state.register_price_source(lambda model, binding=None: my_rate_card.lookup(model))
```

## Eval history and automatic baselines

Every `evaluate(...)`, `evaluate_async(...)` and `cogerra eval` run is
recorded with the exact model ref (resolved to `name@version` when versioned),
pass rate, usage, cost and duration. Re-running the same eval name (the
`metadata={"name": ...}` or CLI target `file:entry`) automatically finds the
previous run and reports the delta plus fixed/regressed cases:

```text
✓ 42/42 passed (100.0%) · +4.0 pts vs eval_7f3a · $0.0012 · eval_1c9b · .cogerra/state.db
```

`report.metadata` gains `eval_id`, and when a previous run exists `baseline_id`
and `baseline_delta`. The CLI `--baseline path.json` still works for an
explicit baseline. `evaluate_repeated` records one summary, not one row per
repetition.

**Compact by default.** The ledger stores the run summary plus per-case
outcomes only (`name`, `passed`, `score`) — enough for exact fixed/regressed
diffs without copying dataset inputs, expected answers, actual outputs or
judge details into SQLite for every run. Large evals therefore keep a small
row in `.cogerra/state.db`; the ledger still grows by one compact row per
run. Keep full reports as files with `--output report.json` / `report.save(...)`,
or opt in to storing the complete report in SQLite with
`state.configure_state(full_reports=True)` or
`COGERRA_STATE_FULL_REPORTS=1`.

## CLI receipts and inspectability

Stateful commands print a short receipt; `--json` remains clean JSON for CI:

```text
✓ promoted support-triage@2 → prod · previous @1 kept for rollback · .cogerra/state.db
✓ set acme/internal-7b · input 0.2 / output 0.6 USD per 1,000,000 · .cogerra/state.db
```

Inspect or export the ledger directly:

```bash
cogerra state show              # path, counts, aliases
cogerra state export --json     # models, versions, evals, prices
sqlite3 .cogerra/state.db '.tables'
```

## Extend and integrate

| Need | Default | Hook / bring your own |
|---|---|---|
| State & registry | SQLite `.cogerra/state.db` | `state.configure_state(store=my_store)` with any object implementing the `StateStore` protocol (Postgres, HTTP, MLflow, your platform) |
| Pricing | Bundled estimates + SQLite/CONFIG overrides | `state.register_price_source(fn)` calling your billing/rate-card service |
| Lifecycle sync | Local ledger | `state.register_hook("eval" \| "model.registered" \| "model.promoted" \| "model.rolled_back", fn)` |
| Export / backup | SQLite file, `state export` JSON | Copy the file or subscribe with a hook to mirror into MLflow/W&B/your warehouse |
| Turn tracking off | On by default | `COGERRA_STATE=off` or `state.configure_state(enabled=False)` — flows and fine-tuning still work |
| Full eval reports in DB | Compact summary + per-case outcomes | `COGERRA_STATE_FULL_REPORTS=1` or `state.configure_state(full_reports=True)`; otherwise write full reports to files with `--output` |
| Missing capability | — | Implement `StateStore`/price source/hook; no fork required |

Hooks are observers: a failing hook logs a warning and never blocks an eval,
package or promotion. Everything above is stdlib-only and offline by default.

## See also

- [The improvement loop](improvement-loop.md) — hands-on tutorial: auto-recorded evals, auto-baseline diffs, fine-tuning, promote/rollback and agent-driven iteration
- [Taking an agent to production](agent-lifecycle.md) — the full team playbook and evidence checklist
- [Evals](evals.md) · [Evaluating your agent](evaluating-agents.md) — datasets, judges, reports, CI gates
- [Fine-tuning a model](fine-tuning.md) · [Portable models](portable-models.md) — train, score and package
- [Models](models.md) — bindings, providers, credentials, versioned tuned models
- [Observability](observability.md) · [Integrations](integrations.md) — traces, metrics and external systems
- [CLI reference](cli.md) — `models`, `pricing`, `state`, `eval` receipts
