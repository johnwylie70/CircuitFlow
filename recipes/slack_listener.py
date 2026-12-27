"""Triage Slack messages as they arrive — a signed webhook, a queue, a worker.

No factory, no board: an event comes in from Slack, a worker flow decides
what it is, and the decision is whatever your code does next (reply,
alert, log, forward). The queue gives you retries, dedupe and a dead-letter
hook for free; `on_event`/`rate_limit` on `serve` give you analytics and a
cap.

    SLACK_SIGNING_SECRET=... python recipes/slack_listener.py
    # point your Slack app's Request URL at http://<host>:3000/slack

Slack's URL-verification challenge is answered automatically by
`slack_route`; every event is signature-verified by `slack_auth` before it
reaches the queue.
"""
import os

from circuitflow import Queue, notify, serve, slack_auth, slack_route, worker

inbox = Queue("slack-messages", backend="sqlite")


@worker(queue="slack-messages")
def triage_message(event: dict) -> dict:
    """One incoming Slack event: what is it, and what should happen."""
    inner = event.get("event") or {}
    text = (inner.get("text") or "").lower()
    channel = inner.get("channel") or ""
    if any(word in text for word in ("down", "outage", "500", "urgent")):
        return {"text": text, "route": "page-oncall", "channel": channel}
    return {"text": text, "route": "reply-later", "channel": channel}


if __name__ == "__main__":
    secret = os.environ.get("SLACK_SIGNING_SECRET")
    if not secret:
        raise SystemExit("set SLACK_SIGNING_SECRET (your Slack app's signing secret)")
    # This process is the INTAKE side: the signed endpoint goes live and
    # events queue up. The PROCESSING side is the @worker above, run with:
    #
    #     circuitflow queue recipes/slack_listener.py
    #
    # (two processes in production — intake and processing scale apart;
    # for one process, call run_workers(triage_message) alongside serve.)
    serve({"/slack": slack_route(inbox)}, port=3000,
          auth=slack_auth(secret), rate_limit=120)
