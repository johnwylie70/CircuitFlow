# Terminology

The words on these pages come from three places: industry-standard terms
we use as the field uses them (lease, dead-letter, cron, judge, guardrail,
sandbox); standard terms we give a specific meaning of our own (flow,
agent, harness, station, lane, park); and terms that are ours alone
(dialect, probe pack, then steps, plant). Each entry below says which
page explains it in depth.

## Core ideas

- **[Agent](agents.md)** — one step that asks a model: the docstring is
  the prompt, the arguments are the material, the return annotation says
  what shape the answer takes. Tools are plain functions; calling the
  agent runs the ask-tool-answer loop until the model answers.
- **[Brief](harness.md)** — the standing instructions a harness works
  from, loaded from a file or a docstring. A brief can add instructions;
  it can never remove a role's powers.
- **[Dialect](dialects.md)** — a third-party agent framework (LangGraph,
  Google ADK, Microsoft Agent Framework, OpenAI Agents SDK, BeeAI,
  CrewAI, LlamaIndex, Strands) running inside a factory lane as the
  lane's body.
- **[Flow](flows.md)** — an ordinary Python function marked `@flow`.
  Function calls are steps, `if` is a branch, `return` ends the run. No
  graph builder, no state schema, no compile step.
- **[Harness](harness.md)** — a step that does work instead of answering
  a question: a standing brief, a project folder, a curated tool set, and
  named exit operations. It finishes by choosing an exit.
- **[Lane](factory.md)** — a thread of the plant that works one ticket
  at a time through the pipeline. The manager allocates tickets to lanes;
  each lane runs the pipeline (or a custom body) in its own worktree.
- **[Park](runs.md)** — a run stopped at a human-approval pause: the
  question and answers so far are stored, the run ends `parked`, and a
  person can answer later (maybe in another process, after a restart).
  Resuming replays the answers in call order and continues.
- **[Station](factory.md#built-in-station-roles)** — one step of a factory pipeline
  (plan, build, validate, review, …). The role is the preset: it supplies
  the exit operations, tool grants, and standing brief; a docstring can
  add instructions but never remove the role's powers.
- **[Tool](agents.md#tools)** — a plain Python function the model can
  call: the schema is read from the signature, so there is nothing to
  declare twice. Tools are how agents reach beyond the prompt — search,
  shell, file I/O, HTTP, anything you write.

## The factory

- **[Board](board.md)** — the plant's intake and memory: tickets wait in
  a queue, the plant claims them, works them in flight, parks them at the
  gate, and finishes them. `MemoryBoard` (ephemeral) and `SqliteBoard`
  (a file) ship in the package; a Jira or GitHub adapter implements the
  same surface.
- **[Exit operations](harness.md#exit-operations)** — the named ways a harness or
  station can finish: `complete`, `send_back`, `file_ticket`, `notify`,
  `attach`, `error`. A role's brief can add instructions but never remove
  its exits; the harness validates that it actually chose one.
- **[Gate](gates.md)** — a batch approval hold: held items wait for a
  decision while the caller keeps working. In a factory, a finished pass
  parks at the Review lane until a person approves or sends it back, and
  the plant keeps claiming while it waits.
- **[Manager](factory.md)** — the factory's production line boss:
  distributes work to lanes in the right order, respecting dependencies
  and feature grouping, and decides which worktrees each feature builds
  in. A deterministic floor handles dependencies first; an AI overlay can
  suggest better orderings but never overrides explicit decisions. Every
  plan is validated before execution.
- **[Plant](factory.md)** — the whole running factory: the watcher that
  claims tickets, the manager that allocates them, the lanes that work
  them, the gate that holds finished passes, and the then-steps that run
  after approval. `factory(...).serve()` is the plant loop.
- **[Then steps](factory.md)** — the release steps (`integrate`, `deploy`,
  `release-pr`, …) that run after the gate drains: merging lanes into the
  mainline, verifying the combined tree, deploying.
- **[Trail](board.md)** — the per-ticket record of what each station did:
  stations append to it as they work, and the board shows it.

## Running and recording

- **[Durable run](runs.md)** — a run recorded event by event (node
  boundaries, args, results) in a store you can inspect, audit, and
  resume after. The record lives in `.circuitflow/runs.db` by default;
  `circuitflow inspect <run-id>` reads it back.
- **[Budget](budget.md)** — a token/spend cap with optional persistence:
  record reported usage, read `used` / `remaining` / `exceeded`, and call
  `check()` to raise `BudgetExceeded`. The factory’s `budget_tokens=` and
  model-binding caps use the same primitive.
- **[Lease](queues.md)** — a time-limited claim on a queue item: a
  worker claims an item for a lease, heartbeats while the handler runs,
  and the item returns to the queue (or dead-letters) when the lease
  expires. A crashed worker no longer strands an item forever.
- **[Loopback](factory.md)** — a retry edge in a factory
  pipeline: when a station rejects work (`validate` sends back to
  `build`), the findings ride forward into the next attempt. Bounded by
  `max_attempts`; exhaustion raises `RetryExhausted` so the caller
  decides where the work goes.
- **[Queue](queues.md)** — where work waits *between* runs: producers put
  items in, a worker flow claims one at a time, and people can inspect,
  pause, and retry. Named, durable, with retries, backoff, idempotency
  keys, and a dead-letter state.
- **[Run record](runs.md)** — the row and ordered events a `RunStore`
  keeps for one run: header (entry, status, started/ended, args, result,
  error) plus one row per node boundary. Outputs are JSON text, never
  pickled. A broken store can never break your flow.
- **[Worker](queues.md)** — a flow marked `@worker(queue="…")` that
  claims items from a queue and runs the handler once per claim, with
  heartbeats, retries, and traceable runs when given a RunStore.
- **[Worktree](worktrees.md)** — a git worktree: a second checkout of the
  same repo in a different folder, so parallel lanes can build without
  stepping on each other. Onboarding can symlink untracked state (default),
  copy-on-write clone, copy, or leave it bare; the factory's manager decides
  which features share a tree.

## Safety and evaluation

- **[CircuitFlow EvalKit](evals.md)** — the eval framework: datasets,
  judges, and CI-gated comparisons. Save the customer questions that
  matter, turn a model comparison into a repeatable eval, and gate merges
  on the result.
- **[Guardrail](guardrails.md)** — a callable that receives a value at a
  seam (input material, output result, tool result) and answers: `None`
  to pass, a string to block with that reason, or raise `GuardBlocked`.
  Guards are plain callables, so your existing validators slot in
  unchanged.
- **[Judge](judges.md)** — a model (or a rule) that grades an output
  against a criterion. Judges power evals, retry edges, and safety
  checks; they are the "did this pass?" half of the loop.
- **[Probe pack](checking-agent-safety.md)** — a named set of safety
  probes (injection, leakage, harmful output, …) run against an agent to
  check it is safe before production. Packs are composable and
  CI-gateable.
- **[Retry edge](flows.md#retries)** — produce, judge, and loop back with
  findings: `retry(step, judge, work)` runs up to `max_attempts` laps,
  feeding the judge's findings into the next attempt. Exhaustion raises
  `RetryExhausted` with the last result so the caller decides where the
  work goes (escalate, file a ticket, fall back).
- **[Sandbox](sandbox.md)** — the isolation boundary between "what the
  model asked for" and "what the machine actually did": a project folder,
  a tool allow-list, and (optionally) a container or VM boundary. The
  term is standard; the implementation is ours.

## Fleet and knowledge

- **[Fleet](fleet.md)** — many factories, one Fleet Manager: the wire
  contract between a factory (a long-lived plant with a served board) and
  the manager that watches it, issues keys, polls factories, dedupes
  events, and queues actions for factories that are offline.
- **[Knowledge](knowledge.md)** — a store beside the flow, searched per
  run: the store is announced (name and description), a `search_<store>`
  tool is available when the model can call tools, and the top passages
  are injected when it cannot. `MemoryStore` and `HttpStore` ship in the
  package; a real vector database plugs in through `register_engine`.
- **[Peer](fleet.md)** — another factory in the fleet: a ticket filed
  from a peer always lands in Backlog with provenance (`from_ref` +
  `external_id`), and actions are applied idempotently by the owning
  plant.

## Standards we use

The terms below are industry terms the field uses as-is; CircuitFlow
adopts them without redefining:

- **Cron** — the schedule syntax (`0 9 * * *`) the `@schedule` decorator
  accepts; `every=N` is the simpler alternative.
- **Dead-letter** — the terminal state a queue item reaches after its
  retry budget is exhausted; an `on_fail` hook fires once when an item
  dies.
- **OTLP** — OpenTelemetry's wire protocol; the telemetry layer emits
  spans in OTLP so any collector (Jaeger, Grafana, …) can read them.
- **RAG** — retrieval-augmented generation: the pattern of searching a
  store and injecting the top passages into the prompt. CircuitFlow's
  `Knowledge` is a RAG store with a protocol.
- **Vector** — an embedding of text into a high-dimensional space where
  "near" means "semantically similar"; vector stores search by distance.