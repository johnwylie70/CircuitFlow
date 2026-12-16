# Examples

Complete, self-contained programs covering the core CircuitFlow building blocks—from a single `@flow` to a local coding factory.

---

## 1. Support triage (`@flow` + `@agent` + tool)

Route incoming tickets using an LLM classifier backed by a plain-Python tool:

```python
from circuitflow import agent, flow

CONFIG = {
    "models": {
        "fast": {"provider": "openai", "model": "gpt-4o-mini"},
    }
}


def lookup_account(account_id: str) -> dict:
    """Look up subscription tier and SLA status for an account.

    account_id: internal account identifier
    """
    return {"account_id": account_id, "tier": "enterprise", "sla_minutes": 15}


@agent(model="fast", tools=[lookup_account])
def classify(ticket: dict) -> str:
    """Reply with exactly one word: urgent or normal.
    Call lookup_account first; enterprise accounts with errors are urgent.
    """


def page_oncall(ticket: dict) -> dict:
    return {**ticket, "route": "oncall"}


def enqueue(ticket: dict) -> dict:
    return {**ticket, "route": "queue"}


@flow
def triage(ticket: dict) -> dict:
    severity = classify(ticket)
    if severity.strip().lower() == "urgent":
        return page_oncall(ticket)
    return enqueue(ticket)
```

```bash
export OPENAI_API_KEY=sk-...
circuitflow run triage.py --input '{"account_id": "acct-42", "subject": "500 on checkout"}'
circuitflow inspect <run-id>
```

---

## 2. Knowledge-backed Q&A (`@agent` + `MemoryStore`)

Attach a knowledge store in `CONFIG["stores"]`. CircuitFlow automatically exposes a `search_product_faq` tool (or pre-fetches top passages for models without tool calling):

```python
from circuitflow import agent, flow

CONFIG = {
    "models": {
        "fast": {"provider": "openai", "model": "gpt-4o-mini"},
    },
    "stores": {
        "Product FAQ": {
            "engine": "memory",
            "description": "Return policy, shipping windows, and warranty rules.",
            "documents": [
                "Returns are accepted within 30 days of delivery in original packaging.",
                "Standard shipping takes 3 to 5 business days; express takes 1 to 2 days.",
                "Hardware includes a 1-year limited manufacturer warranty.",
            ],
        }
    },
}


@agent(model="fast", knowledge=["Product FAQ"])
def answer_question(question: str) -> str:
    """Answer the customer's question using only the Product FAQ store."""


@flow
def support_qa(input: dict) -> dict:
    reply = answer_question(input["question"])
    return {"reply": reply}
```

Swap `"engine": "memory"` for `"http"`, `"chroma"`, `"qdrant"`, or `"pgvector"` without changing your flow code—see [Knowledge](knowledge.md).

---

## 3. Human approval pause (`@flow` + `ui.confirm`)

Pause a workflow before a sensitive action and resume it later from another process or CLI call:

```python
from circuitflow import flow, ui


def draft_refund(order_id: str, amount: float) -> dict:
    return {"order_id": order_id, "amount": amount}


@flow
def refund_approval(input: dict) -> dict:
    refund = draft_refund(input["order_id"], input["amount"])
    if not ui.confirm(f"Approve ${refund['amount']:.2f} refund for {refund['order_id']}?"):
        return {**refund, "status": "rejected"}
    return {**refund, "status": "approved"}
```

Run with `--park` so the flow pauses cleanly instead of blocking on stdin:

```bash
circuitflow run refund.py --input '{"order_id": "ORD-109", "amount": 120.0}' --park
# Prints: {"status": "flow_parked", "question": {...}, "runId": "<run-id>"}

circuitflow resume <run-id> --answer true
```

See [In production](enterprise.md#human-approval-pauses) for programmatic `Parked` handling and replay semantics.

---

## 4. Local coding factory (`factory` + `SqliteBoard`)

Run an automated `plan → build → validate → review` pipeline on your machine with a browser-served Kanban board and a human approval gate:

```python
from circuitflow import factory, station
from circuitflow.board import SqliteBoard

CONFIG = {
    "models": {
        "claude-code": {
            "provider": "cli",
            "cli": "claude-code",
            "model": "claude-opus-5-5",
            "effort": "high",
        }
    }
}

board = SqliteBoard(".circuitflow/board.sqlite3")
board.add({
    "id": "WEB-1",
    "title": "Export CSV excludes hidden columns",
    "status": "Ready for Factory",
    "labels": ["factory-ready"],
})


@station(role="review")
def review(work: dict) -> dict:
    """Verify UI changes in headless Playwright before approving."""


local_factory = factory(
    board=board,
    project="/path/to/your-project",
    model="claude-code",
    queue={"status": "Ready for Factory", "label": "factory-ready"},
    lanes=2,
    worktrees=True,
    pipeline=["plan", "build", "validate", review],
    loopbacks={"validate": "build", "review": "build"},
    gate="human",
    then=["integrate"],
)

if __name__ == "__main__":
    local_factory.serve(port=8765)   # opens the board at http://127.0.0.1:8765
```

For full station roles, custom lane bodies, and CI mode (`once()`), see [Factory](factory.md) and [The board](board.md).
