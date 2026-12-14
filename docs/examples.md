# Examples

Complete programs, each also runnable from its home page. Start with
the first; the rest land on their topic pages as the features ship.

## Triage — a workflow in plain Python

The docs home flow, whole: load a ticket, branch on priority, act.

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
```

```bash
circuitflow run triage.py --input '{"ticket_id": 7}'   # traced, recorded
circuitflow inspect <run-id>                           # every node event
```

## Coming next, on their pages

- **Folders** — files → loop → save, the classic batch pipeline
  (→ [Node functions](nodes.md#example-folders-in-summaries-out))
- **RAG** — an attached store an agent searches (→ [Knowledge](knowledge.md))
- **Slack to board** — two integrations, a loop, a schedule
  (→ [In production](enterprise.md#deploying-apis-and-workers))
- **Parked approval** — a run pauses for a person and resumes
  (→ [In production](enterprise.md#human-approval-pauses))
- **API from a workflow** — a webhook-start flow served as an endpoint
  (→ [In production](enterprise.md), with the slice)
