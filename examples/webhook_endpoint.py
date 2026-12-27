"""A flow as a webhook endpoint on a given port — with analytics and a rate cap.

    python examples/webhook_endpoint.py            # serves on :8000
    curl -X POST localhost:8000/triage -d '{"ticket": 42}'

Two seams, both optional:

- ``on_event=`` — the request lifecycle as plain dicts (``request`` on
  arrival, ``result``/``error`` at the end). Point it at your analytics
  sink; a raising hook is logged and dropped, it never breaks the endpoint.
- ``rate_limit=`` — requests per 60-second window, per route, per
  process. Over the cap is a 429 before anything else runs, so the auth
  path is protected too. Fixed window and per-process by design: for
  per-client keys or fleet-wide caps, put a gateway in front — or use
  the async shape at the bottom of this file (``queue_route`` + a queue
  ``rate_limit`` checked at claim time).
"""

from circuitflow import flow
from circuitflow.serve import serve


@flow
def triage(payload: dict) -> dict:
    """The work itself — anything a flow can do, a webhook can serve."""
    ticket = payload.get("ticket", "?")
    return {"lane": "priority" if ticket != "?" else "backlog", "ticket": ticket}


def analytics(event: dict) -> None:
    """One line per request: kind, path, and the outcome."""
    print("[analytics] %s %s %s" % (event["kind"], event.get("path", ""),
                                    event.get("status", event.get("error", ""))))


if __name__ == "__main__":
    # Sync shape: the request waits for the result. Add stream=True for
    # SSE node events, token="…" for the shared-secret gate, or
    # build_app(...) instead of serve(...) to mount under your own ASGI
    # server (uvicorn/gunicorn) — same kwargs either way.
    serve({"/triage": triage}, port=8000,
          on_event=analytics, rate_limit=60)

    # Async shape (long-running work): the request enqueues and answers
    # 202 with an item id; a worker flow claims and runs it. The queue's
    # own rate_limit is checked at claim time — the fleet-wide cap:
    #
    #   inbox = Queue("triage", rate_limit=1000)
    #   app = build_app({"/triage": queue_route(inbox)})
    #
    #   @worker(queue="triage")
    #   def drain(item): ...
