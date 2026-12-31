---
name: cogerra
description: Author and run Cogerra flows, agents, harness steps and factories; route "workflow" vs "factory" and canvas vs Python; map the library's capabilities to its docs.
---

# Cogerra — authoring skill

Cogerra (MIT, github.com/johnwylie70/Cogerra) is a plain-Python library and
runtime for workflows, agents and software factories. It is NOT a graph DSL: a
flow is ordinary Python; `if` branches, `for` loops, `return` ends the run.

**The docs and the repo outrank this skill.** Search the docs
(`https://www.circuitry.dev/docs/cogerra/...`, or in Circuitry:
`help.search` / `help.getArticle`) and check the installed package (`pip show
cogerra`) before advising. Never recall Cogerra API from pretraining.
The repo has `docs/`, `recipes/` and `examples/` to copy from.

## Route first — "workflow" and "factory" have two meanings each

1. **"Workflow"** =
   - **visual workflow document** (Circuitry canvas document: nodes, edges,
     triggers) when the user wants a diagram they can see, edit, arrange, step
     through or test in the editor;
   - **headless automation** (Cogerra Python `@flow` in the code editor)
     when it runs unattended, on a schedule, from a webhook, as a server, in
     parallel, with code-heavy control flow, or is versioned/CI/reused.
     Python is more flexible than a canvas: if a diagram is wanted from a
     better implementation, author Python and render it (`cogerra graph
     FILE`) rather than downgrading to nodes.
2. **A workflow is not a factory.** A `@flow` can build code OR design/produce
   a thing that does something (a design, plan, artwork, video, analysis, data
   transform). A **factory** is specifically **code-building with stations**:
   tickets on a board walking plan → build → validate → review with loop-backs,
   worktrees and a gate. Use a factory only when the output is code through
   stations/tickets. "Design/make a thing that does X" → `@flow`.
3. **Factory** = Circuitry Factory document (visual board/canvas, when the
   watchable board + Review lane is the point) or Cogerra `factory(...)`.
   Shortform `factory(...)` is the standard plant; **long-form `@factory`** +
   tuned `@station`s (hooks, `brief_file`, model, tools) is for elaborate
   setups — conditional routing, deterministic verifier stations, per-task
   skills and instruments. A pipeline can mix role strings and Station objects;
   break out only the station that needs a skill or hook.
4. **Ambiguous?** Ask ONE question: a workflow document in the editor, or
   Cogerra Python you can schedule/run headless? Otherwise infer:
   schedule/unattended/Python/CI → Python; "show me / diagram / canvas" →
   workflow document.

## Building blocks

- `@flow` — entry function; calls become traced steps. Run `python file.py`,
  or `cogerra run file.py --input '{...}'` for streaming + a durable record.
- `@agent` — one model call (docstring = prompt): tools, knowledge stores,
  typed output, guardrails; API models, local Ollama, or CLI coding agents
  (`provider: "cli"`, e.g. `model="claude-code"`, `"opencode"`).
- `@harness` — headless coding-agent session scoped to a project folder:
  file/shell tools, a brief, named exit operations (`exits=`), `skills=[...]`.
- `factory(...)` — the shortform plant over a ticket Board: `pipeline`,
  `loopbacks`, `gate`, `then`, `board`, `project`, `model`, `lanes`,
  `worktrees`. `serve()` hosts the board; `once()` runs one batch and exits.
- `@factory` — longform lane body: `def lane(ticket, stations):` calls
  `stations.plan/build/validate/review(...)` with ordinary Python control flow.
- `@station` — tune a role station: docstring extra brief, `brief_file=`,
  `model=`, `tools=`, `exits=`, `before=` / `after=` hooks. A modified
  envelope/result can be returned from a hook; RAISING routes as a station
  ERROR (→ Triage), so a failed check should return
  `{"exit": "send_back", "findings": "..."}` from `after` or be a deterministic
  station (below).
- `@manager` — lane allocation/relatedness policy.
- `@proc` / `@tool` — expose a flow or function as an agent-callable tool.
- `FleetManager` — coordinate several factories (routing, peer review,
  release approvals, shared boards).
- `fine_tune(...)` — optional `[finetune]` extra: evals/traces/corpus →
  records → train → held-out scorecard → package → `job.promote("prod")`;
  packaged models register versions in the local state ledger and work as
  bindings `@agent(model="name@prod")` / `name@2`.

## Deterministic stations (zero tokens)

A plain Python function in `pipeline=[...]` (or `stations=[...]`) is a station
with no model call. Return an exit dict like any station; `{"exit":
"send_back", "findings": "..."}` loops back via `loopbacks` keyed by the
function `__name__` (name it `validate` to match `loopbacks={"validate":
"build"}`). If it accepts `project=`, it receives the lane's project folder —
the worktree once Build opened it — and every station after Build also sees
`work["worktree"]`. Older one-arg callables keep working.

```python
def validate(work, project=None):
    report = run_oracle(project, work)            # parity / pixel diff / tests
    if not report.ok:
        return {"exit": "send_back", "findings": report.summary}
    return {"exit": "complete", "summary": "ok", "report": report.path}

plant = factory(board="local", project=PROJECT, worktrees=True,
                pipeline=["build", validate],
                loopbacks={"validate": "build"}, gate="human")
```

With `worktrees=True` a tree opens at first Build (not for Plan/research);
every later station runs in that tree in both shortform and longform.

## Authoring recipe

1. Write `<project>/.circuitry/factories/<name>.py` (or the project's own
   path). Open it in the editor if there is one.
2. Pick the smallest form: `@flow` for an automation/design/produce job;
   shortform `factory(...)` for a standard code plant; longform `@factory` only
   for conditional routing/custom loops; tuned `@station`s only where a role
   needs a skill, hook, model or tools.
3. Put reusable skill text in a `SKILL.md` folder and pass it via
   `@agent(skills=[...])` / `@harness(skills=[...])`, or `brief_file=` on a
   station. Keep project facts in context/docstrings, not the skill body.
4. Verify before claiming it works: `python -m py_compile FILE`; run one pass
   with a test board/ticket (`plant.once()`) or `cogerra run FILE --input
   JSON`; inspect the trail/result; report the exact run command.
   `cogerra graph FILE` renders the flow for visualisation.
5. Never put credentials in code/chat: use the project's env/secret store and
   Cogerra auth hooks.

## Evals, fine-tuning and proving improvement (MLOps)

The full tutorial is `/docs/cogerra/improvement-loop`; coverage and hooks
are in `/docs/cogerra/mlops`.

- **Eval auto-recording** — `evaluate(...)` / `evaluate_async(...)` /
  `cogerra eval FILE --dataset ...` record each run automatically in
  `.cogerra/state.db` (zero setup; `COGERRA_STATE_DB` to move it,
  `COGERRA_STATE=off` to disable). The ledger stores compact outcomes
  (`name`, `passed`, `score`) by default — full reports stay files via
  `--output` or opt in with `COGERRA_STATE_FULL_REPORTS=1`. The report
  gains `metadata["eval_id"]`; a repeat run of the same suite name gets
  `baseline_id` / `baseline_delta`.
  CLI prints a receipt on stderr (`✓ 2/3 passed · -33.3 pts vs eval_… · 1 regressed`)
  and stdout JSON includes `auto_baseline.diff` (fixed/regressed cases).
- **Auto cost/pricing** — agent usage is metered and priced from the local
  ledger seed, `CONFIG["pricing"]` overrides, or
  `state.register_price_source(fn)`; missing price = unknown (`None`), never 0.
- **Versions/promotion** — `job.package(...)` registers an immutable version;
  `job.promote("prod")` / `job.rollback("prod")`; bind with
  `@agent(model="name@prod")` (alias) or `name@2` (pinned). CLI:
  `cogerra models list|show|promote|rollback|history`,
  `cogerra finetune promote|rollback BUNDLE --to prod`.
- **Inspect/export/extend** — `cogerra state show|export`,
  `cogerra pricing list|show|set`; swap the store via
  `state.configure_state(store=my_store)` (StateStore protocol), observe
  lifecycle events with `state.register_hook(...)`. The DB is an index over
  portable bundle files; `state export` backs up its history.
- **Agent-driven loop** — run eval, change one thing, rerun the SAME suite
  name, read `auto_baseline`/`baseline_delta`, revert on `regressed`, promote
  only when proof is clean; pin CI with `--baseline file --fail-on-regression`.

## Capability map — what else the library does

Each topic has a docs page under `/docs/cogerra/<page>`:

- **flows** — control flow, retries, reuse (`flows`).
- **agents** — tools, MCP/integrations, knowledge/memory, sessions, guardrails
  (`agents`, `knowledge`, `integrations`, `models`).
- **harness** — `@harness` briefs, tools, exits, CLI agents, sandbox (`harness`,
  `sandbox`).
- **factory** — plant loop, journey, recipes (`factory`, `journey`, `recipes`).
- **stations** — roles, hooks, manager, spec splitting (`factory`).
- **board** — lanes, fields, spec ledger, API, issues (`board`, `issues`).
- **compose** — plain pieces for a custom plant: Board (memory/SQLite/Postgres),
  Queue/`@worker` (`enqueue`/`worker`), Worktree, Gate, Budget, allocation,
  procedures, scheduling (`@schedule`), FleetManager (`custom-pipelines`,
  `queues`, `worktrees`, `gates`, `budget`, `procedures`, `scheduling`,
  `fleet`, `fleet-design`, `nodes`).
- **ops** — run records (`runs`/`inspect`), observability, logging, monitoring,
  debugging, guardrails, safety evals, enterprise, migration (`runs`,
  `observability`, `logging`, `monitoring-agents`, `debugging`, `guardrails`,
  `safety`, `safety-evals`, `enterprise`, `migration`).
- **serving** — `serve()` APIs, streaming, auth hooks, rate limits, webhook
  routes, bundling (`serving`).
- **evals** — evalkit, judges, datasets, CI gates, safety probes, grading
  production runs, auto-recorded runs/auto-baseline (`evals`, `judges`,
  `evaluating-agents`, `improvement-loop`).
- **fine-tuning** — `fine_tune` records → train → held-out scorecard →
  package/promote, portable models, GGUF/WASM, remote runners (`fine-tuning`,
  `training-data`, `portable-models`, `finetune-cli`, `finetune-api`).
- **mlops** — local SQLite ledger, model versions/promotions/rollback, eval
  history/baselines, pricing/cost, hooks and custom stores (`mlops`,
  `improvement-loop`, `models`, `cli`).
- **deploy** — Circuitry cloud vs your cloud (AWS, GCP, Azure, K8s), CI
  (`deploy`).
- **cli** — every `cogerra` subcommand including `models`, `pricing`,
  `state`, `finetune`, `queue`, `fleet` (`cli`).
- **dialects** — LangGraph, ADK, MAF, OpenAI Agents, CrewAI, LlamaIndex,
  Strands bridges and bundle targets (`dialects`).
