"""Webhook serving — a flow as an HTTP endpoint (`circuitflow[serve]`).

The writer's webhook-start emission (§22.4) has FastAPI as its default
dialect; this is the runtime it targets. Plain endpoints over plain
functions:

    from circuitflow.serve import build_app, serve

    app = build_app({"/triage": triage_flow})
    serve({"/triage": triage_flow}, port=8000)          # uvicorn, blocking

A POST's JSON body becomes the flow's input (non-object JSON wraps as
``{"value": …}``; no/invalid JSON means ``{}``). The return value maps
like the canvas response node: a dict carrying ``body``/``statusCode``
is honoured as-is, any other dict/list is the JSON response body, and
anything else wraps as ``{"result": …}``. A flow exception is a 500
``{"error": "Type: message"}`` — the endpoint stays up.

Optional shared-token verification: `token=` (or the
CIRCUITFLOW_WEBHOOK_TOKEN environment variable) requires the
``X-CircuitFlow-Token`` header; mismatch is a 401 before the flow runs.
Streaming: `stream=True` on any HTTP dialect turns the endpoint into
server-sent events — each runner event as one `data:` frame as it
happens, closing with the outcome frame. Routes given as
``(module, entry_name)`` tuples stream real node events; plain
callables stream their closing result frame. Lambda does not stream
(API Gateway responses are not SSE) and says so at build time.

An `auth=` callable (your JWT/OIDC verifier, API-key lookup, …) receives
``{"method", "path", "headers", "body", "raw"}`` headers-lowercased and
must return truthy; falsy or raising fails closed with 401. Both may be
set. `raw` is the request body exactly as received (bytes) — signature
verifiers need it, because re-serialised JSON will not HMAC-match. The
built-in `slack_auth` / `github_auth` / `stripe_auth` factories verify
those services' signatures; `slack_route` also answers Slack's URL
verification challenge.

`on_event=` is the analytics seam: the hook sees the request lifecycle —
``{"kind": "request", "path": …}`` on arrival and exactly one terminal
event, ``{"kind": "result", "path": …, "status": …}`` or
``{"kind": "error", "path": …, "error": "Type: msg"}`` for flow
exceptions. Hook errors are logged and dropped — analytics never breaks
the endpoint. (Streaming routes stream their node frames to the client
already; `on_event` covers the lifecycle, not every frame.)

`rate_limit=` is the cheap security seam: at most N requests per 60-second
window, counted per route path, per process; over the cap is a 429 before
anything else runs. Fixed window, stdlib-only, no per-client keys — for
burst shaping or per-client limits use your gateway, or the async shape
(`queue_route` + a queue `rate_limit` checked at claim time).

Every dialect shares one contract — POST JSON in, flow result out,
response-node shape honoured, optional shared-token gate (§22.11's
decided set, FastAPI first; the deploy *bundles* stay deferred P3 per
§22.11b — these are cloud-neutral source, not bundles):

- FastAPI: `build_app` / `webhook_app` / `serve` (uvicorn) — `[serve]`
- Flask: `flask_app` — a WSGI app object for gunicorn, or `serve_flask`
  for local dev — `[flask]`
- Django: `django_view(fn)` + `django_urls(routes)` — views and a
  urlconf for the user's own project (their settings, their urls.py
  includes these) — `[django]`
- Starlette: `starlette_app(routes)` — the lightweight ASGI app
  FastAPI itself is built on, without the validation layer — `[starlette]`
- Lambda: `lambda_handler(routes)` — an API Gateway proxy-format
  handler ready for `aws-lambda-py`; routes by the event path — no extra
- stdlib: `serve_stdlib(routes, ...)` — a zero-dependency
  `http.server` for local testing — no extra

Extras are lazy; importing this module pulls nothing, and building a
dialect without its extra fails naming the exact `pip install`.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import threading
import time
from typing import Any, Callable, Dict, Mapping, Optional, Union

from .debuglog import get_logger
from .models.base import CircuitFlowError

_log = get_logger("serve")

Routes = Union[Mapping[str, Callable[..., Any]], Callable[..., Any]]


def _emit(on_event: Optional[Callable[[Dict[str, Any]], Any]], event: Dict[str, Any]) -> None:
    """The `on_event=` hook: see the request lifecycle (analytics, audit).
    The hook never breaks the endpoint — its errors are logged and dropped."""
    if on_event is None:
        return
    try:
        on_event(event)
    except Exception as exc:
        _log.warning("on_event hook raised (%s); the request continues", exc)


class _RateLimiter:
    """Fixed-window request cap for webhook routes: at most `limit`
    requests per `window` seconds, counted per route path, per process.
    Fails closed — over the cap is a 429, never a silent pass."""

    def __init__(self, limit: int, window: float = 60.0):
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise CircuitFlowError(
                "rate_limit must be a positive integer (requests per 60-second window)")
        self.limit = limit
        self.window = float(window)
        self._lock = threading.Lock()
        self._state: Dict[str, tuple] = {}

    def allow(self, route: str) -> bool:
        now = time.monotonic()
        with self._lock:
            start, count = self._state.get(route, (now, 0))
            if now - start >= self.window:
                start, count = now, 0
            count += 1
            self._state[route] = (start, count)
            return count <= self.limit


def _limiter(rate_limit: Optional[int]) -> Optional[_RateLimiter]:
    return _RateLimiter(rate_limit) if rate_limit is not None else None


def _framework():
    try:
        import fastapi
        from fastapi.responses import JSONResponse
    except ImportError:
        raise CircuitFlowError(
            "serving needs FastAPI — pip install circuitflow[serve]")
    return fastapi, JSONResponse


def _normalise_result(result: Any) -> tuple:
    """(status, body) — the shared response mapping for every dialect."""
    if isinstance(result, dict) and ("body" in result or "statusCode" in result):
        body = result.get("body", {})
        if not isinstance(body, (dict, list)):
            body = {"body": body}
        return int(result.get("statusCode", 200)), body
    if isinstance(result, (dict, list)):
        return 200, result
    return 200, {"result": result}


def _respond(JSONResponse: Any, result: Any):
    status, body = _normalise_result(result)
    return JSONResponse(body, status_code=status)


def _expected_token(token: Optional[str]) -> Optional[str]:
    return token if token is not None else os.environ.get("CIRCUITFLOW_WEBHOOK_TOKEN")


def _authorised(auth: Optional[Callable[[Dict[str, Any]], Any]], info: Dict[str, Any]) -> bool:
    """The `auth=` hook: your callable sees {method, path, headers, body}
    (headers lower-cased) and returns truthy to allow. Raising or lying
    falsy both fail closed (401) — your identity provider's errors must
    never become an open door. Both token= and auth= may be set; both
    must pass."""
    if auth is None:
        return True
    try:
        return bool(auth(info))
    except Exception as exc:
        _log.warning("auth hook raised (%s); denying request", exc)
        return False


def _event_frames(route: Any, payload: Dict[str, Any], *,
                  on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
                  route_path: str = ""):
    """SSE frames (`data: {json}\n\n`) for one streaming request.

    The route runs in a thread feeding a queue. A `(module, entry)`
    tuple route runs under the trace runner, so every node-boundary
    event streams as it happens; a plain callable route streams one
    closing frame with its result (there are no node events to stream
    from a function the runner did not drive — said plainly rather
    than dressed up). The last frame is always the outcome:
    ``{"status": "done", "result": …}`` or ``{"status": "error", …}``.
    When `on_event` is given, the lifecycle's terminal event (result
    or error) is emitted here — the stream's frames go to the client;
    the hook sees the outcome, not every frame.
    """
    import json as _json
    import queue as _queue

    frames: "Any" = _queue.Queue()

    def target() -> None:
        try:
            if isinstance(route, tuple):
                from .core.runner import run as _traced_run

                module, entry = route
                result = _traced_run(module, entry, (payload,),
                                     on_event=lambda e: frames.put(e))
            else:
                result = route(payload)
            _emit(on_event, {"kind": "result", "path": route_path, "status": 200})
            frames.put({"status": "done", "result": result})
        except Exception as exc:  # streamed, not raised: the stream is the response
            error = "%s: %s" % (type(exc).__name__, exc)
            _emit(on_event, {"kind": "error", "path": route_path, "error": error})
            frames.put({"status": "error", "error": error})
        finally:
            frames.put(None)

    threading.Thread(target=target, daemon=True).start()
    while True:
        item = frames.get()
        if item is None:
            break
        yield "data: " + _json.dumps(item, default=str) + "\n\n"


def _is_stream_route(route: Any) -> bool:
    return isinstance(route, tuple)


def _endpoints(routes: Routes, path: str, stream: bool = False) -> Dict[str, Callable[..., Any]]:
    endpoints = {path: routes} if callable(routes) else dict(routes)  # type: ignore[arg-type]
    for route_path, route in endpoints.items():
        if isinstance(route, tuple) and not stream:
            raise CircuitFlowError(
                "route %s is a (module, entry) tuple: tuple routes stream "
                "runner events and need stream=True on this dialect" % route_path)
    return endpoints


def build_app(routes: Routes, *, path: str = "/webhook", title: str = "CircuitFlow",
              token: Optional[str] = None, auth: Optional[Callable[[Dict[str, Any]], Any]] = None,
              stream: bool = False, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
              rate_limit: Optional[int] = None) -> Any:
    """A FastAPI app exposing each route path as a POST webhook endpoint.

    `routes` is either one flow function (mounted at `path`) or a
    ``{"/path": flow_fn}`` mapping. Returns the FastAPI app (unrun).
    `on_event` sees the request lifecycle; `rate_limit` caps requests
    per route per 60-second window (429 when over).
    """
    fastapi, JSONResponse = _framework()
    expected_token = _expected_token(token)
    limiter = _limiter(rate_limit)
    app = fastapi.FastAPI(title=title)

    @app.get("/health")
    def health() -> Dict[str, bool]:
        return {"ok": True}

    endpoints = _endpoints(routes, path, stream)
    for route_path, fn in endpoints.items():
        def make_handler(flow_fn: Callable[..., Any], bound_path: str) -> Callable[..., Any]:
            async def handler(request: Any) -> Any:
                _emit(on_event, {"kind": "request", "path": bound_path})
                if limiter is not None and not limiter.allow(bound_path):
                    _emit(on_event, {"kind": "result", "path": bound_path, "status": 429})
                    return JSONResponse({"error": "rate limit exceeded"}, status_code=429)
                if expected_token and request.headers.get("x-circuitflow-token") != expected_token:
                    _emit(on_event, {"kind": "result", "path": bound_path, "status": 401})
                    return JSONResponse({"error": "unauthorized"}, status_code=401)
                try:
                    payload = await request.json()
                except Exception:
                    payload = {}
                if not isinstance(payload, dict):
                    payload = {"value": payload}
                if not _authorised(auth, {"method": "POST", "path": bound_path,
                                          "headers": {k.lower(): v for k, v in request.headers.items()},
                                          "body": payload,
                                          "raw": await request.body()}):
                    _emit(on_event, {"kind": "result", "path": bound_path, "status": 401})
                    return JSONResponse({"error": "unauthorized"}, status_code=401)
                if stream:
                    from fastapi.responses import StreamingResponse

                    return StreamingResponse(
                        _event_frames(flow_fn, payload, on_event=on_event, route_path=bound_path),
                        media_type="text/event-stream")
                try:
                    from starlette.concurrency import run_in_threadpool

                    result = await run_in_threadpool(flow_fn, payload)
                except Exception as exc:
                    _log.warning("webhook %s flow raised: %s", bound_path, exc)
                    _emit(on_event, {"kind": "error", "path": bound_path,
                                     "error": "%s: %s" % (type(exc).__name__, exc)})
                    return JSONResponse(
                        {"error": "%s: %s" % (type(exc).__name__, exc)},
                        status_code=500)
                status, body = _normalise_result(result)
                _emit(on_event, {"kind": "result", "path": bound_path, "status": status})
                return JSONResponse(body, status_code=status)
            # `from __future__ import annotations` postpones evaluation, so
            # FastAPI cannot resolve `request` to its Request type — set the
            # real annotation or it is treated as a body parameter (422).
            handler.__annotations__ = {"request": fastapi.Request}
            return handler

        app.post(route_path)(make_handler(fn, route_path))
    return app


def queue_route(queue: Any, *, key: Optional[str] = None,
                priority: Optional[float] = None,
                delay: Optional[float] = None) -> Callable[[Dict[str, Any]], Dict[str, Any]]:
    """A serve route that enqueues a POSTed JSON body onto a named Queue.

    Mount it like any flow route:

        from circuitflow.serve import build_app, queue_route
        app = build_app({"/invoices": queue_route(inbox)})

    The request returns immediately with `202` and the item id
    (`{"id": ..., "queue": ..., "status": "queued"}`); a worker
    process drains the queue. Optional `key=` gives every request the
    same idempotency key; leave it unset for one item per request.
    """
    queue_name = getattr(queue, "name", None)

    def route(payload: Dict[str, Any]) -> Dict[str, Any]:
        item_id = queue.put(payload, key=key, priority=priority,
                            delay=0.0 if delay is None else delay)
        return {"statusCode": 202,
                "body": {"id": item_id, "queue": queue_name, "status": "queued"}}

    route.__name__ = "queue_route_%s" % (queue_name or "queue")
    return route


def _raw_bytes(info: Dict[str, Any]) -> bytes:
    raw = info.get("raw")
    if isinstance(raw, bytes):
        return raw
    if raw is None:
        return b""
    return str(raw).encode("utf-8")


def _header(info: Dict[str, Any], name: str) -> str:
    return (info.get("headers") or {}).get(name) or ""


def slack_auth(signing_secret: str, *, tolerance: float = 300.0) -> Callable[[Dict[str, Any]], bool]:
    """An `auth=` hook verifying Slack's request signature.

    Slack signs every Events API call with ``X-Slack-Signature``
    (``v0=<hmac-sha256>`` over ``v0:<timestamp>:<raw body>``) and
    ``X-Slack-Request-Timestamp``. The hook recomputes the HMAC over the
    raw body and rejects anything whose signature does not match or whose
    timestamp falls outside `tolerance` seconds (replay defence):

        serve({"/slack": slack_route(inbox)},
              auth=slack_auth(os.environ["SLACK_SIGNING_SECRET"]))
    """
    def verify(info: Dict[str, Any]) -> bool:
        sig = _header(info, "x-slack-signature")
        ts = _header(info, "x-slack-request-timestamp")
        if not sig.startswith("v0=") or not ts:
            return False
        try:
            age = abs(time.time() - float(ts))
        except ValueError:
            return False
        if age > tolerance:
            return False
        base = b"v0:" + ts.encode("utf-8") + b":" + _raw_bytes(info)
        expected = "v0=" + hmac.new(signing_secret.encode("utf-8"), base,
                                    hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, sig)
    return verify


def github_auth(secret: str) -> Callable[[Dict[str, Any]], bool]:
    """An `auth=` hook verifying GitHub's ``X-Hub-Signature-256``
    (``sha256=<hmac-sha256>`` over the raw body)."""
    def verify(info: Dict[str, Any]) -> bool:
        sig = _header(info, "x-hub-signature-256")
        if not sig.startswith("sha256="):
            return False
        expected = "sha256=" + hmac.new(secret.encode("utf-8"), _raw_bytes(info),
                                        hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, sig)
    return verify


def stripe_auth(secret: str, *, tolerance: float = 300.0) -> Callable[[Dict[str, Any]], bool]:
    """An `auth=` hook verifying Stripe's ``Stripe-Signature`` header
    (``t=<ts>,v1=<sig>,…``): HMAC-SHA256 over ``<ts>.<raw body>``, any of
    the listed ``v1`` signatures matching, timestamp within `tolerance`
    seconds."""
    def verify(info: Dict[str, Any]) -> bool:
        header = _header(info, "stripe-signature")
        ts = ""
        sigs = []
        for part in header.split(","):
            part = part.strip()
            if part.startswith("t="):
                ts = part[2:]
            elif part.startswith("v1="):
                sigs.append(part[3:])
        if not ts or not sigs:
            return False
        try:
            age = abs(time.time() - float(ts))
        except ValueError:
            return False
        if age > tolerance:
            return False
        base = ts.encode("utf-8") + b"." + _raw_bytes(info)
        expected = hmac.new(secret.encode("utf-8"), base, hashlib.sha256).hexdigest()
        return any(hmac.compare_digest(expected, sig) for sig in sigs)
    return verify


def slack_route(queue: Any, **kwargs: Any) -> Callable[[Dict[str, Any]], Dict[str, Any]]:
    """A queue route that also answers Slack's URL-verification challenge.

    Slack's Events API first POSTs ``{"type": "url_verification",
    "challenge": "…"}`` and expects the challenge echoed back as the
    response body; every other event is handled like `queue_route`
    (202 + id, worker drains). Pair it with the signature hook:

        serve({"/slack": slack_route(inbox)},
              auth=slack_auth(os.environ["SLACK_SIGNING_SECRET"]))
    """
    inner = queue_route(queue, **kwargs)

    def route(payload: Dict[str, Any]) -> Dict[str, Any]:
        if isinstance(payload, dict) and payload.get("type") == "url_verification":
            return {"statusCode": 200,
                    "body": {"challenge": payload.get("challenge", "")}}
        return inner(payload)

    route.__name__ = "slack_route_%s" % (getattr(queue, "name", None) or "queue")
    return route


def webhook_app(flow_fn: Callable[..., Any], path: str = "/webhook", **kwargs: Any) -> Any:
    """One flow function as one webhook endpoint (the single-route form)."""
    return build_app({path: flow_fn}, **kwargs)


def serve(routes: Routes, *, path: str = "/webhook", host: str = "127.0.0.1",
          port: int = 8000, **kwargs: Any) -> None:
    """Build the app and run it under uvicorn (blocking)."""
    try:
        import uvicorn
    except ImportError:
        raise CircuitFlowError(
            "serving needs uvicorn — pip install circuitflow[serve]")
    app = build_app(routes, path=path, **kwargs)
    uvicorn.run(app, host=host, port=port)


def _flask():
    try:
        import flask
    except ImportError:
        raise CircuitFlowError(
            "the Flask serve dialect needs Flask — pip install circuitflow[flask]")
    return flask


def flask_app(routes: Routes, *, path: str = "/webhook",
              token: Optional[str] = None, auth: Optional[Callable[[Dict[str, Any]], Any]] = None,
              stream: bool = False, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
              rate_limit: Optional[int] = None) -> Any:
    """A Flask (WSGI) app exposing each route as a POST webhook endpoint.

    The dialect gunicorn/other WSGI servers run directly, e.g.
    ``gunicorn 'app:flask_app(routes)'``. Same payload/result/token
    contract as the FastAPI dialect, including `on_event` and
    `rate_limit`.
    """
    import re

    flask = _flask()
    expected_token = _expected_token(token)
    limiter = _limiter(rate_limit)
    app = flask.Flask(__name__)

    @app.get("/health")
    def health():  # type: ignore[unused-variable]
        return {"ok": True}

    for route_path, fn in _endpoints(routes, path, stream).items():
        def make_handler(flow_fn: Callable[..., Any], bound_path: str) -> Callable[..., Any]:
            def handler() -> Any:
                _emit(on_event, {"kind": "request", "path": bound_path})
                if limiter is not None and not limiter.allow(bound_path):
                    _emit(on_event, {"kind": "result", "path": bound_path, "status": 429})
                    return flask.jsonify({"error": "rate limit exceeded"}), 429
                if expected_token and flask.request.headers.get("X-CircuitFlow-Token") != expected_token:
                    _emit(on_event, {"kind": "result", "path": bound_path, "status": 401})
                    return flask.jsonify({"error": "unauthorized"}), 401
                payload = flask.request.get_json(silent=True) or {}
                if not isinstance(payload, dict):
                    payload = {"value": payload}
                if not _authorised(auth, {"method": "POST", "path": bound_path,
                                          "headers": {k.lower(): v for k, v in flask.request.headers.items()},
                                          "body": payload,
                                          "raw": flask.request.get_data()}):
                    _emit(on_event, {"kind": "result", "path": bound_path, "status": 401})
                    return flask.jsonify({"error": "unauthorized"}), 401
                if stream:
                    return flask.Response(
                        _event_frames(flow_fn, payload, on_event=on_event, route_path=bound_path),
                        mimetype="text/event-stream")
                try:
                    result = flow_fn(payload)
                except Exception as exc:
                    _log.warning("flask webhook %s flow raised: %s", bound_path, exc)
                    _emit(on_event, {"kind": "error", "path": bound_path,
                                     "error": "%s: %s" % (type(exc).__name__, exc)})
                    return flask.jsonify(
                        {"error": "%s: %s" % (type(exc).__name__, exc)}), 500
                status, body = _normalise_result(result)
                _emit(on_event, {"kind": "result", "path": bound_path, "status": status})
                return flask.jsonify(body), status
            return handler

        endpoint_name = "route_" + re.sub(r"[^A-Za-z0-9_]", "_", route_path).strip("_")
        app.add_url_rule(route_path, endpoint=endpoint_name,
                         view_func=make_handler(fn, route_path), methods=["POST"])
    return app


def serve_flask(routes: Routes, *, path: str = "/webhook", host: str = "127.0.0.1",
                port: int = 8000, **kwargs: Any) -> None:
    """Run the Flask dialect locally (development; production: gunicorn)."""
    flask_app(routes, path=path, **kwargs).run(host=host, port=port)


def lambda_handler(routes: Routes, *, path: str = "/webhook",
                   token: Optional[str] = None, auth: Optional[Callable[[Dict[str, Any]], Any]] = None,
                   stream: bool = False, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
                   rate_limit: Optional[int] = None) -> Callable[..., Dict[str, Any]]:
    """An AWS Lambda handler (API Gateway proxy format) for the flows.

    Stdlib only — no Mangum needed for the proxy contract:

        handler = lambda_handler({"/triage": triage_flow})
        # in your Lambda entry module:  handler = lambda_handler(routes)

    The event path selects the route (a trailing-path match also
    accepts stage prefixes); the JSON body is the flow input and the
    result maps through the same response contract as HTTP dialects.
    `on_event` and `rate_limit` work as in the HTTP dialects; the rate
    cap counts per matched route, and the limiter lives in the handler
    instance (one warm container = one window set — for a hard global
    cap use the queue intake or your gateway).
    """
    import base64
    import json as _json

    if stream:
        raise CircuitFlowError(
            "lambda_handler does not stream: API Gateway responses are not "
            "server-sent events — use an HTTP dialect (FastAPI/Starlette/Flask) "
            "for streaming, or the plain request/response contract here")
    expected_token = _expected_token(token)
    limiter = _limiter(rate_limit)
    endpoints = _endpoints(routes, path, stream)

    def respond(status: int, body: Any) -> Dict[str, Any]:
        return {"statusCode": status,
                "headers": {"Content-Type": "application/json"},
                "body": _json.dumps(body)}

    def handler(event: Any, context: Any = None) -> Dict[str, Any]:
        event = event or {}
        headers = {str(k).lower(): v for k, v in (event.get("headers") or {}).items()}
        _emit(on_event, {"kind": "request", "path": str(event.get("path") or path)})
        if expected_token and headers.get("x-circuitflow-token") != expected_token:
            _emit(on_event, {"kind": "result", "path": str(event.get("path") or path),
                             "status": 401})
            return respond(401, {"error": "unauthorized"})
        route = str(event.get("path") or path)
        fn = endpoints.get(route)
        if fn is None:
            for candidate_path, candidate in endpoints.items():
                if route.endswith(candidate_path):
                    fn = candidate
                    route = candidate_path
                    break
        if fn is None:
            _emit(on_event, {"kind": "result", "path": route, "status": 404})
            return respond(404, {"error": "no route for %s" % route})
        if limiter is not None and not limiter.allow(route):
            _emit(on_event, {"kind": "result", "path": route, "status": 429})
            return respond(429, {"error": "rate limit exceeded"})
        raw = event.get("body") or ""
        if event.get("isBase64Encoded") and raw:
            try:
                raw = base64.b64decode(raw).decode("utf-8")
            except Exception:
                raw = ""
        try:
            payload = _json.loads(raw) if isinstance(raw, str) and raw.strip() else {}
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {"value": payload}
        if not _authorised(auth, {"method": str(event.get("httpMethod") or "POST"),
                                  "path": route, "headers": headers, "body": payload,
                                  "raw": (raw.encode("utf-8") if isinstance(raw, str) else (raw or b""))}):
            _emit(on_event, {"kind": "result", "path": route, "status": 401})
            return respond(401, {"error": "unauthorized"})
        try:
            result = fn(payload)
        except Exception as exc:
            _log.warning("lambda webhook %s flow raised: %s", route, exc)
            _emit(on_event, {"kind": "error", "path": route,
                             "error": "%s: %s" % (type(exc).__name__, exc)})
            return respond(500, {"error": "%s: %s" % (type(exc).__name__, exc)})
        status, body = _normalise_result(result)
        _emit(on_event, {"kind": "result", "path": route, "status": status})
        return respond(status, body)

    return handler


def _django():
    try:
        import django
        from django.http import JsonResponse
        from django.urls import path as django_path
        from django.views.decorators.csrf import csrf_exempt
    except ImportError:
        raise CircuitFlowError(
            "the Django serve dialect needs Django — pip install circuitflow[django]")
    return django, JsonResponse, django_path, csrf_exempt


def django_view(flow_fn: Callable[..., Any], *, token: Optional[str] = None,
                auth: Optional[Callable[[Dict[str, Any]], Any]] = None,
                stream: bool = False, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
                rate_limit: Optional[int] = None,
                _shared_limiter: Optional[_RateLimiter] = None) -> Any:
    """One flow function as a Django view (POST JSON in, JSON out).

    Wire it into the project's urlconf directly or via `django_urls`;
    the view is csrf-exempt (webhooks carry no session cookie) and
    answers the shared contract: token header gate, response-node
    shape honoured, flow exceptions as 500 ``{"error": ...}``.
    `on_event` and `rate_limit` work as in the HTTP dialects; the
    cap counts per request path.
    """
    django, JsonResponse, _path, csrf_exempt = _django()
    if isinstance(flow_fn, tuple) and not stream:
        raise CircuitFlowError(
            "a (module, entry) tuple route streams runner events and needs "
            "stream=True on this dialect")
    expected_token = _expected_token(token)
    limiter = _shared_limiter if _shared_limiter is not None else _limiter(rate_limit)

    @csrf_exempt
    def view(request: Any) -> Any:
        route_path = getattr(request, "path", "")
        if request.method != "POST":
            return JsonResponse({"error": "method not allowed"}, status=405)
        _emit(on_event, {"kind": "request", "path": route_path})
        if expected_token and request.headers.get("X-CircuitFlow-Token") != expected_token:
            _emit(on_event, {"kind": "result", "path": route_path, "status": 401})
            return JsonResponse({"error": "unauthorized"}, status=401)
        if limiter is not None and not limiter.allow(route_path):
            _emit(on_event, {"kind": "result", "path": route_path, "status": 429})
            return JsonResponse({"error": "rate limit exceeded"}, status=429)
        try:
            import json as _json
            payload = _json.loads(request.body.decode("utf-8")) if request.body else {}
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {"value": payload}
        if not _authorised(auth, {"method": "POST", "path": route_path,
                                  "headers": {k.lower(): v for k, v in request.headers.items()},
                                  "body": payload,
                                  "raw": request.body or b""}):
            _emit(on_event, {"kind": "result", "path": route_path, "status": 401})
            return JsonResponse({"error": "unauthorized"}, status=401)
        if stream:
            from django.http import StreamingHttpResponse

            return StreamingHttpResponse(
                _event_frames(flow_fn, payload, on_event=on_event, route_path=route_path),
                content_type="text/event-stream")
        try:
            result = flow_fn(payload)
        except Exception as exc:
            _log.warning("django webhook flow raised: %s", exc)
            _emit(on_event, {"kind": "error", "path": route_path,
                             "error": "%s: %s" % (type(exc).__name__, exc)})
            return JsonResponse(
                {"error": "%s: %s" % (type(exc).__name__, exc)}, status=500)
        status, body = _normalise_result(result)
        _emit(on_event, {"kind": "result", "path": route_path, "status": status})
        return JsonResponse(body, status=status, safe=isinstance(body, dict))

    return view


def django_urls(routes: Routes, *, path: str = "/webhook",
                token: Optional[str] = None, auth: Optional[Callable[[Dict[str, Any]], Any]] = None,
                stream: bool = False, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
                rate_limit: Optional[int] = None) -> list:
    """URLconf entries for the routes — include in the project urls.py.

        # urls.py
        from circuitflow.serve import django_urls
        urlpatterns = [path("api/", include(django_urls({"/triage": triage})))]

    Path converters are not interpreted: route keys are literal paths
    (leading slash optional), matching the other dialects. One shared
    rate limiter counts across the whole urlconf, per path.
    """
    _django_module, _JsonResponse, django_path, _csrf = _django()
    limiter = _limiter(rate_limit)
    return [
        django_path(route_path.lstrip("/"),
                    django_view(fn, token=token, auth=auth, stream=stream,
                                on_event=on_event, rate_limit=rate_limit,
                                _shared_limiter=limiter),
                    name="circuitflow_" + route_path.strip("/").replace("/", "_"))
        for route_path, fn in _endpoints(routes, path, stream).items()
    ]


def _starlette():
    try:
        from starlette.applications import Starlette
        from starlette.responses import JSONResponse as StarletteJSONResponse
        from starlette.routing import Route
    except ImportError:
        raise CircuitFlowError(
            "the Starlette serve dialect needs Starlette — "
            "pip install circuitflow[starlette]")
    return Starlette, StarletteJSONResponse, Route


def starlette_app(routes: Routes, *, path: str = "/webhook",
                  token: Optional[str] = None, auth: Optional[Callable[[Dict[str, Any]], Any]] = None,
                  stream: bool = False, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
                  rate_limit: Optional[int] = None) -> Any:
    """A Starlette (ASGI) app — FastAPI's engine without its layer.

    Same contract as `build_app`, including `on_event` and `rate_limit`;
    run under uvicorn/gunicorn ASGI workers like any Starlette
    application.
    """
    Starlette, JSONResponse, Route = _starlette()
    from starlette.responses import StreamingResponse as _StreamingResponse
    expected_token = _expected_token(token)
    limiter = _limiter(rate_limit)

    async def health(request: Any) -> Any:
        return JSONResponse({"ok": True})

    route_defs = [Route("/health", health, methods=["GET"])]
    for route_path, fn in _endpoints(routes, path, stream).items():
        def make_handler(flow_fn: Callable[..., Any], bound_path: str) -> Callable[..., Any]:
            async def handler(request: Any) -> Any:
                _emit(on_event, {"kind": "request", "path": bound_path})
                if limiter is not None and not limiter.allow(bound_path):
                    _emit(on_event, {"kind": "result", "path": bound_path, "status": 429})
                    return JSONResponse({"error": "rate limit exceeded"}, status_code=429)
                if expected_token and request.headers.get("x-circuitflow-token") != expected_token:
                    _emit(on_event, {"kind": "result", "path": bound_path, "status": 401})
                    return JSONResponse({"error": "unauthorized"}, status_code=401)
                try:
                    payload = await request.json()
                except Exception:
                    payload = {}
                if not isinstance(payload, dict):
                    payload = {"value": payload}
                if not _authorised(auth, {"method": "POST", "path": bound_path,
                                          "headers": {k.lower(): v for k, v in request.headers.items()},
                                          "body": payload,
                                          "raw": await request.body()}):
                    _emit(on_event, {"kind": "result", "path": bound_path, "status": 401})
                    return JSONResponse({"error": "unauthorized"}, status_code=401)
                if stream:
                    return _StreamingResponse(
                        _event_frames(flow_fn, payload, on_event=on_event, route_path=bound_path),
                        media_type="text/event-stream")
                try:
                    from starlette.concurrency import run_in_threadpool

                    result = await run_in_threadpool(flow_fn, payload)
                except Exception as exc:
                    _log.warning("starlette webhook %s flow raised: %s", bound_path, exc)
                    _emit(on_event, {"kind": "error", "path": bound_path,
                                     "error": "%s: %s" % (type(exc).__name__, exc)})
                    return JSONResponse(
                        {"error": "%s: %s" % (type(exc).__name__, exc)}, status_code=500)
                status, body = _normalise_result(result)
                _emit(on_event, {"kind": "result", "path": bound_path, "status": status})
                return JSONResponse(body, status_code=status)
            return handler

        route_defs.append(Route(route_path, make_handler(fn, route_path), methods=["POST"]))
    return Starlette(routes=route_defs)


def stdlib_handler(routes: Routes, *, path: str = "/webhook",
                   token: Optional[str] = None, auth: Optional[Callable[[Dict[str, Any]], Any]] = None,
                   stream: bool = False, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
                   rate_limit: Optional[int] = None) -> Any:
    """A zero-dependency `http.server` handler class for the routes.

    For local testing and tiny hosts — no extra installed. Pair with
    `serve_stdlib`, or mount the class in your own HTTPServer.
    """
    import json as _json
    from http.server import BaseHTTPRequestHandler

    expected_token = _expected_token(token)
    limiter = _limiter(rate_limit)
    endpoints = _endpoints(routes, path, stream)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            _log.debug("stdlib http: %s", args[0] % args[1:] if args else "")

        def _reply(self, status: int, body: Any) -> None:
            raw = _json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802 (http.server's API)
            if self.path.split("?")[0] == "/health":
                self._reply(200, {"ok": True})
            else:
                self._reply(404, {"error": "no route for %s" % self.path})

        def do_POST(self) -> None:  # noqa: N802 (http.server's API)
            route_path = self.path.split("?")[0]
            _emit(on_event, {"kind": "request", "path": route_path})
            if expected_token and self.headers.get("X-CircuitFlow-Token") != expected_token:
                _emit(on_event, {"kind": "result", "path": route_path, "status": 401})
                self._reply(401, {"error": "unauthorized"})
                return
            fn = endpoints.get(route_path)
            if fn is None:
                _emit(on_event, {"kind": "result", "path": route_path, "status": 404})
                self._reply(404, {"error": "no route for %s" % route_path})
                return
            if limiter is not None and not limiter.allow(route_path):
                _emit(on_event, {"kind": "result", "path": route_path, "status": 429})
                self._reply(429, {"error": "rate limit exceeded"})
                return
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            try:
                payload = _json.loads(raw.decode("utf-8")) if raw else {}
            except Exception:
                payload = {}
            if not isinstance(payload, dict):
                payload = {"value": payload}
            if not _authorised(auth, {"method": "POST", "path": route_path,
                                      "headers": {k.lower(): v for k, v in self.headers.items()},
                                      "body": payload,
                                      "raw": raw}):
                _emit(on_event, {"kind": "result", "path": route_path, "status": 401})
                self._reply(401, {"error": "unauthorized"})
                return
            if stream:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                for frame in _event_frames(fn, payload, on_event=on_event, route_path=route_path):
                    self.wfile.write(frame.encode("utf-8"))
                    self.wfile.flush()
                return
            try:
                result = fn(payload)
            except Exception as exc:
                _log.warning("stdlib webhook %s flow raised: %s", route_path, exc)
                _emit(on_event, {"kind": "error", "path": route_path,
                                 "error": "%s: %s" % (type(exc).__name__, exc)})
                self._reply(500, {"error": "%s: %s" % (type(exc).__name__, exc)})
                return
            status, body = _normalise_result(result)
            _emit(on_event, {"kind": "result", "path": route_path, "status": status})
            self._reply(status, body)

    return Handler


def serve_stdlib(routes: Routes, *, path: str = "/webhook", host: str = "127.0.0.1",
                 port: int = 8000, token: Optional[str] = None,
                 auth: Optional[Callable[[Dict[str, Any]], Any]] = None,
                 stream: bool = False, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
                 rate_limit: Optional[int] = None) -> None:
    """Serve the routes on stdlib http.server, blocking. Local testing."""
    from http.server import ThreadingHTTPServer

    server = ThreadingHTTPServer((host, int(port)),
                                 stdlib_handler(routes, path=path, token=token, auth=auth,
                                                stream=stream, on_event=on_event,
                                                rate_limit=rate_limit))
    _log.info("circuitflow stdlib server on http://%s:%d", host, port)
    try:
        server.serve_forever()
    finally:
        server.server_close()


__all__ = ["build_app", "webhook_app", "queue_route", "serve", "flask_app", "serve_flask",
           "lambda_handler", "django_view", "django_urls", "starlette_app",
           "stdlib_handler", "serve_stdlib",
           "slack_auth", "github_auth", "stripe_auth", "slack_route"]
