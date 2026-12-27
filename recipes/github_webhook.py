"""React to GitHub webhooks — signed intake, queued events, one worker.

`github_auth` verifies GitHub's `X-Hub-Signature-256` over the raw body;
`queue_route` answers 202 and hands the event to a worker. Push and pull
request events become items; everything else is ignored by the worker's
own filter.

    GITHUB_WEBHOOK_SECRET=... python recipes/github_webhook.py
    # point your repo's webhook at http://<host>:3000/github
"""
import os

from circuitflow import Queue, serve, github_auth, queue_route, worker

inbox = Queue("github-events", backend="sqlite")


@worker(queue="github-events")
def handle_event(event: dict) -> dict:
    """One webhook delivery: keep what matters, drop the rest."""
    kind = event.get("hook") or event.get("zen") and "ping" or "?"
    if kind == "push":
        return {"kind": "push", "ref": event.get("ref"),
                "commits": len(event.get("commits") or [])}
    if kind == "pull_request":
        pr = event.get("pull_request") or {}
        return {"kind": "pull_request", "action": pr.get("action"),
                "number": pr.get("number")}
    return {"kind": "ignored"}


if __name__ == "__main__":
    secret = os.environ.get("GITHUB_WEBHOOK_SECRET")
    if not secret:
        raise SystemExit("set GITHUB_WEBHOOK_SECRET (your webhook's secret)")
    serve({"/github": queue_route(inbox)}, port=3000,
          auth=github_auth(secret), rate_limit=120)
