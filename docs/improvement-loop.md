# The improvement loop: iterate, compare, prove

**Intent:** change an agent (prompt, model or weights) and know whether the
change made it better or worse.

**Outcome:** every eval is recorded automatically; each new run is compared
with the previous run of the same suite, naming fixed and regressed cases; a
fine-tuned model is packaged as a version, proven on the same suite, and can be
promoted or rolled back.

You do not need to keep a spreadsheet of prompt versions, eval scores or
fine-tune runs. Cogerra records each eval in the local state ledger and
compares every new run with the previous run of the same suite automatically,
so the question **“did this change improve or regress the agent?”** has an
answer in the CLI output, the JSON report and the ledger. This is the hands-on
tutorial; for the ledger, pricing and integration reference see
[MLOps coverage](mlops.md).

```text
eval → see score + eval_id
  ↑            │
  │            ├─ change a prompt / model binding → rerun → auto-baseline diff (fixed / regressed)
  │            ├─ prompt plateau? fine-tune evals → package (v1) → evaluate on the same suite
  │            └─ promote the winner (prod) / roll back on regression
  └──────────────────── every run stays in .cogerra/state.db ────────────────────
```

This tutorial uses a tiny **offline** agent so every command runs with no key;
swap in your own agent when you are ready. The same cycle applies to the
`examples/triage/` agent and to any `@flow` / `@agent`.

## 1. Create a tiny agent and its eval suite

**Intent:** have a small agent to change and a fixed definition of “correct”.

**Outcome:** one agent file and one three-case suite; the suite name stays the
same for every run.

Create two files in your project.

**`loop/classify.py`**

```python
from cogerra import agent


def _route(messages):
    text = messages[-1]["content"].lower()
    if "down" in text or "outage" in text:
        return "urgent"
    if "invoice" in text or "refund" in text:
        return "billing"
    return "normal"


CONFIG = {"models": {"fast": {"provider": "fake", "reply": _route}}}


@agent(model="fast")
def route(question: str) -> str:
    """Return one label: urgent, billing or normal."""
```

**`loop/evals/customer-questions.jsonl`**

```jsonl
{"name": "outage", "input": "Checkout is down", "expected": "urgent", "tags": ["high-risk"]}
{"name": "invoice", "input": "My invoice is wrong", "expected": "billing", "tags": ["billing"]}
{"name": "thanks", "input": "Thanks for the help", "expected": "normal", "tags": ["general"]}
```

Keep the suite identity stable — the CLI uses `file:entry` as the suite name
(`loop/classify.py:route`). In Python, name it explicitly and use the same
`metadata={"name": "support-triage"}` on every run.

## 2. Baseline: run the eval once

**Intent:** capture how the agent behaves before changing anything.

**Outcome:** the first eval is recorded with an `eval_id` — no baseline file to
name or maintain.

```bash
cogerra eval loop/classify.py --entry route \
  --dataset loop/evals/customer-questions.jsonl
```

The stdout line stays machine-readable JSON (`eval_done`, `passed`, `total`,
`eval_id`, …); the human receipt goes to stderr:

```text
✓ 3/3 passed (100.0%) · eval_4b2c1d9e · .cogerra/state.db
```

That eval is now in `.cogerra/state.db`. No baseline file was created or
named. The ledger keeps a compact summary and per-case outcomes (`name`,
`passed`, `score`), not the full inputs/outputs — write a full report file with
`--output reports/latest.json` when you want that evidence on disk.

## 3. Iterate: change one thing and rerun the same command

**Intent:** prove whether one change helped or hurt.

**Outcome:** the rerun automatically compares with the previous run: you get a
delta, the names of fixed/regressed cases, and a second linked eval record.

Suppose you tweak the prompt or switch the model binding. Rerun the identical
command (or call `evaluate` again with the same suite name):

```bash
# edit loop/classify.py (prompt, model binding or logic), then:
cogerra eval loop/classify.py --entry route \
  --dataset loop/evals/customer-questions.jsonl
```

Cogerra finds the previous run of the same suite automatically and prints
the delta:

```text
✓ 2/3 passed (66.7%) · -33.3 pts vs eval_4b2c1d9e · 1 regressed · eval_9a77e01f · .cogerra/state.db
```

The JSON stdout also carries the per-case proof:

```json
{
  "status": "eval_done",
  "ok": false,
  "passed": 2,
  "total": 3,
  "eval_id": "eval_9a77e01f",
  "auto_baseline": {
    "id": "eval_4b2c1d9e",
    "delta": -0.333333,
    "diff": {
      "fixed": [],
      "regressed": ["invoice"],
      "added": [],
      "removed": [],
      "pass_rate_delta": -0.333333
    }
  }
}
```

Revert or try the next fix and run again — each run compares with the latest
same-suite run, showing `fixed` / `regressed` cases and `fail` when the suite
gate fails. From Python the same metadata is on the report:

```python
from cogerra.evalkit import evaluate, load_cases

report = evaluate(route, load_cases("loop/evals/customer-questions.jsonl"),
                  metadata={"name": "support-triage"})
print(report.metadata["eval_id"])
print(report.metadata.get("baseline_id"), report.metadata.get("baseline_delta"))
print(report.metadata.get("baseline_id"))  # None on the first run
```

The previous run's fixed/regressed diff is also available as
`report.baseline_diff` after an auto-compared run.

> **Iterating vs CI gating.** Auto-baseline compares to the latest run of the
> same suite — ideal while iterating. For a pinned CI gate use an explicit
> `--baseline reports/baseline.json --fail-on-regression`; the ledger still
> records that run, so the history is complete.

## 4. Inspect the history when you need to

**Intent:** look back at what was tried and back up the evidence.

**Outcome:** a readable list of runs with the exact model version, score,
cost and baseline link.

Every eval row stores the exact model ref (with `name@version` when the model
was versioned), pass rate, usage, cost and its baseline link:

```bash
cogerra state show
cogerra state export > reports/state.json
```

```python
from cogerra.state import SqliteStateStore

store = SqliteStateStore()   # .cogerra/state.db
for row in store.list_evals(name="support-triage"):
    print(row["id"], row["model_version"], row["pass_rate"],
          row["baseline_delta"], row["total_cost"])
```

You can also query the SQLite file directly
(`sqlite3 .cogerra/state.db 'select id,pass_rate,baseline_delta from eval_runs'`).

## 5. When prompts plateau: fine-tune and prove it on the same suite

**Intent:** when prompt/model tweaks stop moving the score, train on the same
eval data and prove the tuned model is actually better before trusting it.

**Outcome:** a versioned, portable model; a held-out scorecard; the same suite
evaluated against the tuned version; one-command rollback if it regresses.

If iteration with prompts and model bindings stalls, turn the same eval cases
into training data. Fine-tuning lives in the optional `[finetune]` extra:

```bash
pip install "cogerra[finetune]"
```

```python
from cogerra_finetune import fine_tune

job = fine_tune(
    "support-triage-tuned",
    "loop/evals/customer-questions.jsonl",   # evals become records
    eval="loop/evals/customer-questions.jsonl",
    base="auto",
    target="auto",
)
job.plan()                          # data card, candidate base models, time/cost
job.run()                           # trains where the compute is
print(job.evaluate())               # base vs tuned held-out scorecard
pkg = job.package(target="ollama")  # registers support-triage-tuned@1
job.promote("prod", by="alice", note="passes held-out gate")
```

`package()` records an immutable version (content hash, manifest, scorecard
and lineage) automatically. Point the agent at the promoted model — alias for
normal use, exact version to pin a run — and rerun the SAME eval command/suite
name:

```python
# in loop/classify.py, swap the binding to the versioned trained model:
CONFIG = {"models": {"fast": {"provider": "ollama",
                              "base_url": "127.0.0.1:11434",
                              "model": "support-triage-tuned@prod"}}}
```

The next eval now compares with the previous run of the same suite, and the
recorded `model_version` resolves the alias to the exact version (for example
`support-triage-tuned@1`). To compare two tuned versions directly, evaluate the
same suite once with `@1` and again with `@2`; the second eval's
`auto_baseline` is the delta between them.

If a new version regresses, roll the alias back — no re-training and no
lost version:

```bash
cogerra models history support-triage-tuned
cogerra models rollback support-triage-tuned --to prod --by bob --note "regression"
# or, on the fine-tune CLI:
cogerra finetune rollback .cogerra/finetune/support-triage-tuned --to prod
```

The next eval records the rollback as another link in the chain. The manifest,
scorecard and lineage stay in the portable bundle, so the model can also be
evaluated or moved on another machine without the ledger.

## 6. Let a coding agent drive the loop

**Intent:** delegate the bookkeeping and iteration to a coding agent while the
proof stays visible.

**Outcome:** the agent runs evals, reads the structured diff, reverts
regressions and promotes only when the evidence is clean — using the same docs
and CLI you use.

Everything here is headless and inspectable, so an agent can run the cycle for
you:

- **In Circuitry Studio:** the assistant uses the Cogerra skill
  (`skills.get({ id: "cogerra" })`) — it maps `@agent`, evals, fine-tuning
  and the state ledger to these docs — and reads the pages with
  `help.search` / `help.getArticle`. Ask it to: *"run the eval, record the
  baseline, change the prompt, rerun and show the auto_baseline diff; only
  promote if nothing regressed."*
- **In any coding agent:** point it at the docs (and the repo skill at
  `skills/cogerra/SKILL.md`). The CLI is built for automation: stdout is
  JSON (use `eval_done` + `auto_baseline.diff.regressed`), receipts go to
  stderr, `--json` is available on `models` / `pricing` / `state`, and every
  command exits 0/1 so CI or an agent can branch on the result.

A safe prompt for an agent:

```text
Read /docs/cogerra/improvement-loop. Run the eval for <file> / <entry>
over <dataset>, record the eval_id, make this change: <change>. Rerun the same
suite and report the auto_baseline delta and the fixed/regressed case names.
If anything regressed, revert. If it improved, leave the change and report the
new baseline eval_id. Do not promote a model unless the auto_baseline diff has
no regressions.
```

## Cheat sheet

| Goal | Command / call |
|---|---|
| Baseline eval (auto-recorded) | `cogerra eval FILE --entry NAME --dataset cases.jsonl` |
| Auto-compare next iteration | rerun the same command |
| Pinned CI baseline | add `--baseline reports/baseline.json --fail-on-regression` |
| Inspect ledger | `cogerra state show` · `cogerra state export` |
| Train + score + package | `fine_tune(...).plan()/run()/evaluate()/package()` |
| Promote / rollback | `job.promote("prod")` · `cogerra models promote …` · `cogerra models rollback …` |
| Versioned binding | `@agent(model="support-triage@prod")` or pin `@2` |
| Pricing | `cogerra pricing list|show|set` or `CONFIG["pricing"]` |

## See also

- [MLOps coverage](mlops.md) — what the ledger records, pricing and hooks
- [Evaluating your agent](evaluating-agents.md) — datasets, judges, kinds of evals and CI
- [Evals](evals.md) — the full evalkit reference
- [Fine-tuning a model](fine-tuning.md) · [Training data](training-data.md) · [Portable models](portable-models.md)
- [Taking an agent to production](agent-lifecycle.md) — rollout, monitoring and the team playbook
