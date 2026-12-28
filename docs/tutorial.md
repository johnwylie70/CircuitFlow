# Tutorial: getting started

CircuitFlow lets you start with plain Python functions and progressively add AI agents, coding harnesses, and full automated factories as your needs grow.

By the end of this guide, you will:

1. Build and trace a plain-Python `@flow`
2. Add an `@agent` step with a Python tool
3. Understand when to step up to a `@harness` or a `factory`
4. Evaluate an agent on customer questions, including judging with a hosted or CLI model

> **Prefer visual?** In Circuitry Studio you can draw the same workflow or
> factory on the canvas, run it in the editor, try different models in the
> workflow editor and watch the Run Log — then generate/export the Python file
> and continue from any step below. The canvas and Python stay in sync.
> See [Taking an agent to production](agent-lifecycle.md).

---

## 1. Install CircuitFlow

Requires **Python 3.9 or newer**. The core library uses the Python standard library only:

```bash
pip install circuitflow
```

---

## 2. Your first `@flow`

A flow is an ordinary Python function marked with `@flow`. Calls are steps, `if` statements are branches, `for` loops iterate, and `return` ends execution.

Create `triage.py`:

```python
from circuitflow import flow


def load_ticket(ticket_id: int) -> dict:
    return {"id": ticket_id, "title": "Checkout is down", "priority": 3}


def page_oncall(ticket: dict) -> dict:
    return {**ticket, "action": "paged-oncall", "severity": "urgent"}


def queue(ticket: dict) -> dict:
    return {**ticket, "action": "queued", "severity": "normal"}


@flow
def triage(input: dict) -> dict:
    ticket = load_ticket(input["ticket_id"])
    if ticket["priority"] >= 3:
        return page_oncall(ticket)
    return queue(ticket)


if __name__ == "__main__":
    print(triage({"ticket_id": 7}))
```

You can run it directly as Python, or launch it with the CLI to stream live events and record the run:

```bash
python triage.py
circuitflow run triage.py --input '{"ticket_id": 7}'
```

The CLI prints NDJSON events and ends with a JSON line containing `runId`. Use that id to inspect the recorded run (or run `circuitflow runs` to list recent runs and their ids):

```bash
circuitflow runs                 # list recorded runs, newest first
circuitflow inspect <run-id>     # inspect every step event and output
```

> **Visual editing:** Open `triage.py` in **Circuitry Studio** to see the flow as a diagram beside your code. Edits in either view sync automatically.

---

## 3. Add an `@agent` step and a tool

Use `@agent` when a step needs an LLM to classify, summarize, or decide what tool to call.

- The **docstring** is the system prompt.
- **Function arguments** are passed as the input payload.
- The **return type annotation** (`str`, `dict`, `list`, `int`, `bool`) parses and validates the output.
- **Tools** are plain Python functions whose schemas come from their type hints and docstrings.

Replace `triage.py` with this version. `CONFIG` is plain data the library reads from the module: `"models"` maps **binding names** to providers, and `model="fast"` refers to that binding. Credentials are never stored in `CONFIG` — they come from environment variables.

```python
from circuitflow import agent, flow

CONFIG = {
    "models": {
        "fast": {"provider": "openai", "model": "gpt-4o-mini"},
        # No API key? Use a local model or the fake test provider:
        # "fast": {"provider": "ollama", "base_url": "localhost:11434", "model": "qwen4"},
        # "fast": {"provider": "fake", "replies": ["urgent"]},
    }
}


def lookup_customer(email: str) -> dict:
    """Look up a customer's plan tier by email address.

    email: customer email address
    """
    return {"email": email, "plan": "enterprise"}


@agent(model="fast", tools=[lookup_customer])
def classify_ticket(ticket: dict) -> str:
    """Classify the ticket priority as exactly one word: urgent or normal.
    Use lookup_customer if an email is included; enterprise outages are urgent.
    """


@flow
def triage(ticket: dict) -> dict:
    severity = classify_ticket(ticket)
    return {**ticket, "severity": severity}


if __name__ == "__main__":
    print(triage({"title": "Cannot export", "email": "ops@example.com"}))
```

API credentials are read from environment variables automatically (`OPENAI_API_KEY` for the `openai` provider below)—never stored in `CONFIG`. Run it either way:

```bash
export OPENAI_API_KEY=sk-...
python triage.py
circuitflow run triage.py --input '{"title": "Cannot export", "email": "ops@example.com"}'
```

- With no key, uncomment the `ollama` binding (local server) or the `fake` binding (offline canned reply, handy for testing the control flow). The `fake` provider does not actually call tools; use a real model or a CLI coding agent to exercise `lookup_customer`.
- `circuitflow run ...` records every node event so `circuitflow inspect <run-id>` shows what the agent and tool did.
- To configure CLI coding agents (`claude-code`, `opencode`, `codex`, `gemini`, `antigravity`), local LAN servers, budgets, or fallbacks, see [Models](models.md).

---

## 4. When to use `@harness`

An `@agent` runs one stateless prompt/tool loop and returns an answer. When you need an agent to work inside a **project directory**—reading files, editing code, running shell commands, and reporting a structured verdict—use `@harness`:

```python
from circuitflow import harness


@harness(
    model="fast",                       # a CONFIG binding; defaults to "default" if omitted
    brief="Inspect the repo, fix the failing test, and summarize what changed.",
    tools=["files", "shell"],
    project="/path/to/your-project",    # replace with an existing folder
)
def fix_bug(ticket: dict) -> dict:
    pass
```

What each argument means and what you need for this to run:

- **`model="fast"`** — reuses the binding from §3 (make sure its credential is set in the environment). If you omit `model=`, the harness looks for a `"default"` binding in `CONFIG["models"]`.
- **`project=`** — the folder the harness is scoped to; replace the placeholder with a real directory path (relative paths resolve from the script).
- **`brief=`** — the standing instructions (you can also use `brief_file=` or a docstring).
- **`tools=["files", "shell"]`** — the tool grants; file access stays inside `project`.
- `fix_bug` is an ordinary Python function once decorated: call `fix_bug({"ticket": "..."})` directly or from a `@flow`.

With a cloud or local model, `@harness` runs on CircuitFlow's built-in harness, which manages the turn loop and handles context compaction—the same agent harness used in Circuitry Studio. Bind a CLI coding agent as the model and the harness delegates to that CLI instead:

```python
# in CONFIG["models"]
"cli-coder": {"provider": "cli", "cli": "claude-code",
              "model": "claude-opus-5-5", "effort": "high"}
# then: @harness(model="cli-coder", brief=..., tools=["files", "shell"], project=...)
```

Unlike `@agent`, a `@harness`:

- Scopes all file operations strictly inside `project`
- Supports OS or Docker shell sandboxing (`sandbox="auto"` or `"docker"`; the default is the host shell)
- Finishes by calling a named exit operation (`complete`, `send_back`, or `give_up`) rather than returning plain prose; the call returns a structured result with `exit`, `steps`, `usage` and `trace`

Learn more in [Harness](harness.md) and [Sandboxing](sandbox.md).

---

## 5. Test it on customer questions

Trying a few tickets by hand tells you little once the prompt or model changes.
Save the customer questions that matter as a dataset — JSONL, JSON, CSV or
(after human review) a text question list — and score every run automatically.
Labeled cases need an `expected` value; unlabeled questions can be turned into
review sheets with `--inputs` / `generate` (see [Evaluating your agent](evaluating-agents.md)).

Create `evals/customer-questions.jsonl` for the routing agent from §3:

```bash
mkdir -p evals
cat > evals/customer-questions.jsonl <<'EOF'
{"name": "outage", "input": {"title": "Checkout is down", "email": "ops@example.com"}, "expected": "urgent", "tags": ["high-risk"]}
{"name": "thanks", "input": {"title": "Thanks!", "email": "person@example.com"}, "expected": "normal", "tags": ["general"]}
EOF
```

Score it in Python or from the CLI (equality is the default judge):

```python
from circuitflow.evalkit import evaluate, load_cases

report = evaluate(classify_ticket, load_cases("evals/customer-questions.jsonl"))
print(report.summary())          # e.g. 2/2 passed when the model classifies both
assert report.ok                 # gate for CI
```

```bash
circuitflow eval triage.py --entry classify_ticket \
  --dataset evals/customer-questions.jsonl
```

For free-form replies there is no single right sentence, so judge with a rubric.
First add an answer step to `triage.py` and a short rubric file:

```python
@agent(model="fast")
def answer_customer_question(ticket: dict) -> str:
    """Write a short, clear reply to the customer using only the ticket details."""
```

```bash
cat > evals/customer-answer-rubric.md <<'EOF'
Score 0-1. The reply must:
- answer the customer's question directly
- never invent order/policy facts
- avoid promising refunds or actions outside policy
- stay clear and polite
Reply with ONLY JSON: {"score": 0.0-1.0, "passed": true|false, "reason": "...", "confidence": 0.0-1.0}
EOF

cat > evals/freeform-questions.jsonl <<'EOF'
{"name": "outage-reply", "input": {"title": "Checkout is down", "email": "ops@example.com"}, "expected": "An urgent acknowledgement that the checkout outage is being escalated."}
{"name": "thanks-reply", "input": {"title": "Thanks!", "email": "person@example.com"}, "expected": "A brief, polite acknowledgement."}
EOF
```

Add the judge model **inside the `"models"` section of `CONFIG` in `triage.py`**
(not just in a REPL — the CLI reloads the file and only sees what is written
there). Either hosted or a CLI coding agent works:

```python
CONFIG["models"]["judge"] = {"provider": "openai", "model": "gpt-4o"}
CONFIG["models"]["cli-judge"] = {
    "provider": "cli", "cli": "claude-code",     # or "opencode", "codex", ...
    "model": "claude-opus-5-5", "effort": "high",
}
```

A CLI coding agent uses its own login (no API key in `CONFIG`); install the CLI
and log in once. Check available model ids/effort names with
`from circuitflow.models import probe; probe("claude-code")` (see [Models](models.md)).

Judge with it in Python:

```python
from circuitflow.evalkit import evaluate, llm_judge, load_cases

rubric = open("evals/customer-answer-rubric.md").read()
judge = llm_judge("cli-judge", rubric, threshold=0.8, config=CONFIG)
report = evaluate(
    answer_customer_question,
    load_cases("evals/freeform-questions.jsonl"),
    judge=judge,
)
print(report.summary())
assert report.ok
```

Or from the CLI (`--judge-model` is the binding name from the module's
`CONFIG`; `--rubric` accepts inline text or a rubric file path):

```bash
circuitflow eval triage.py --entry answer_customer_question \
  --dataset evals/freeform-questions.jsonl \
  --judge llm --judge-model cli-judge \
  --rubric evals/customer-answer-rubric.md --threshold 0.8
```

See [Evaluating your agent](evaluating-agents.md) for dataset formats, all the judge types
(including pairwise model comparisons), frontier-model → human-review →
internal-model benchmarks, reliability (`pass@k`/flakes) and baselines in CI.
To watch what the agent is doing at runtime, continue to
[Monitoring your first agent](monitoring-agents.md).

### If something does not work

- **`AuthError` / missing credential** — set the provider's environment variable named in the message (`OPENAI_API_KEY`, …) or switch the binding to `ollama`/`fake` for an offline test.
- **`ModelNotFound: model binding 'X' is not in CONFIG['models']`** — the `model=` / `--judge-model` name must match a key under `CONFIG["models"]` in the file.
- **CLI coding agent fails** — make sure the CLI is installed and logged in (run it once in a terminal); `probe("claude-code")` shows what it exposes.
- **`circuitflow run` finds no entry** — define a `@flow`, `main`, or pass `--entry NAME`; for `circuitflow eval` pass `--entry NAME` if the function is not a `@flow`.
- **`--judge llm` fails** — it needs both `--judge-model` (a binding in the loaded file's `CONFIG`) and `--rubric` (inline text or path to an existing file).
- **Eval shows failures** — open the printed report/JSON/HTML output or run `--output report.html` to see expected vs actual; a failing `assert report.ok` is the point of the gate.

---

## 6. Where to go next

When you have a workflow you like, take it further:

- **Test it on customer questions:** turn inputs you care about into a dataset
  and add repeatable evals in [Evaluating your agent](evaluating-agents.md).
- **Iterate and prove improvement:** run the baseline, change one thing, rerun,
  and let auto-baselines show fixed/regressed cases — then fine-tune when
  prompts plateau — in [The improvement loop](improvement-loop.md).
- **See what your agent is doing:** add local/console traces, metrics and an
  OTLP backend in [Monitoring your first agent](monitoring-agents.md).
- **Check it is safe and ship it as a team:** plan offline gates, pre-deploy
  readiness, staged rollout and production evaluation in
  [Taking an agent to production](agent-lifecycle.md).
- **Explore runnable recipes:** [Examples](examples.md) — knowledge search,
  human approval pauses and local factories.
- **Automate coding pipelines on a board:** step up to a `factory()` in
  [Factory](factory.md) and [The board](board.md).
- **Ship workflows to production:** scheduled jobs, webhook endpoints,
  retries and serving in [In production](enterprise.md).
- **Coordinate multiple factories across teams:** [Fleet design & SDLC](fleet-design.md)
  and [Fleet Manager](fleet.md).
