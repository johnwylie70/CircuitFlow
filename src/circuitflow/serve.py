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
``{"method", "path", "headers", "body"}`` headers-lowercased and must
return truthy; falsy or raising fails closed with 401. Both may be set.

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

import os
from typing import Any, Callable, Dict, Mapping, Optional, Union

from .debuglog import get_logger
from .models.base import CircuitFlowError

_log = get_logger("serve")

Routes = Union[Mapping[str, Callable[..., Any]], Callable[..., Any]]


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


def _event_frames(route: Any, payload: Dict[str, Any]):
    """SSE frames (`data: {json}\n\n`) for one streaming request.

    The route runs in a thread feeding a queue. A `(module, entry)`
    tuple route runs under the trace runner, so every node-boundary
    event streams as it happens; a plain callable route streams one
    closing frame with its result (there are no node events to stream
    from a function the runner did not drive — said plainly rather
    than dressed up). The last frame is always the outcome:
    ``{"status": "done", "result": …}`` or ``{"status": "error", …}``.
    """
    import json as _json
    import queue as _queue
    import threading as _threading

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
            frames.put({"status": "done", "result": result})
        except Exception as exc:  # streamed, not raised: the stream is the response
            frames.put({"status": "error",
                        "error": "%s: %s" % (type(exc).__name__, exc)})
        finally:
            frames.put(None)

    _threading.Thread(target=target, daemon=True).start()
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
              stream: bool = False) -> Any:
    """A FastAPI app exposing each route path as a POST webhook endpoint.

    `routes` is either one flow function (mounted at `path`) or a
    ``{"/path": flow_fn}`` mapping. Returns the FastAPI app (unrun).
    """
    fastapi, JSONResponse = _framework()
    expected_token = _expected_token(token)
    app = fastapi.FastAPI(title=title)

    @app.get("/health")
    def health() -> Dict[str, bool]:
        return {"ok": True}

    endpoints = _endpoints(routes, path, stream)
    for route_path, fn in endpoints.items():
        def make_handler(flow_fn: Callable[..., Any]) -> Callable[..., Any]:
            async def handler(request: Any) -> Any:
                if expected_token and request.headers.get("x-circuitflow-token") != expected_token:
                    return JSONResponse({"error": "unauthorized"}, status_code=401)
                try:
                    payload = await request.json()
                except Exception:
                    payload = {}
                if not isinstance(payload, dict):
                    payload = {"value": payload}
                if not _authorised(auth, {"method": "POST", "path": route_path,
                                          "headers": {k.lower(): v for k, v in request.headers.items()},
                                          "body": payload}):
                    return JSONResponse({"error": "unauthorized"}, status_code=401)
                if stream:
                    from fastapi.responses import StreamingResponse

                    return StreamingResponse(_event_frames(flow_fn, payload),
                                             media_type="text/event-stream")
                try:
                    from starlette.concurrency import run_in_threadpool

                    result = await run_in_threadpool(flow_fn, payload)
                except Exception as exc:
                    _log.warning("webhook %s flow raised: %s", route_path, exc)
                    return JSONResponse(
                        {"error": "%s: %s" % (type(exc).__name__, exc)},
                        status_code=500)
                return _respond(JSONResponse, result)
            # `from __future__ import annotations` postpones evaluation, so
            # FastAPI cannot resolve `request` to its Request type — set the
            # real annotation or it is treated as a body parameter (422).
            handler.__annotations__ = {"request": fastapi.Request}
            return handler

        app.post(route_path)(make_handler(fn))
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
              stream: bool = False) -> Any:
    """A Flask (WSGI) app exposing each route as a POST webhook endpoint.

    The dialect gunicorn/other WSGI servers run directly, e.g.
    ``gunicorn 'app:flask_app(routes)'``. Same payload/result/token
    contract as the FastAPI dialect.
    """
    import re

    flask = _flask()
    expected_token = _expected_token(token)
    app = flask.Flask(__name__)

    @app.get("/health")
    def health():  # type: ignore[unused-variable]
        return {"ok": True}

    for route_path, fn in _endpoints(routes, path, stream).items():
        def make_handler(flow_fn: Callable[..., Any]) -> Callable[..., Any]:
            def handler() -> Any:
                if expected_token and flask.request.headers.get("X-CircuitFlow-Token") != expected_token:
                    return flask.jsonify({"error": "unauthorized"}), 401
                payload = flask.request.get_json(silent=True) or {}
                if not isinstance(payload, dict):
                    payload = {"value": payload}
                if not _authorised(auth, {"method": "POST", "path": route_path,
                                          "headers": {k.lower(): v for k, v in flask.request.headers.items()},
                                          "body": payload}):
                    return flask.jsonify({"error": "unauthorized"}), 401
                if stream:
                    return flask.Response(_event_frames(flow_fn, payload),
                                          mimetype="text/event-stream")
                try:
                    result = flow_fn(payload)
                except Exception as exc:
                    _log.warning("flask webhook %s flow raised: %s", route_path, exc)
                    return flask.jsonify(
                        {"error": "%s: %s" % (type(exc).__name__, exc)}), 500
                status, body = _normalise_result(result)
                return flask.jsonify(body), status
            return handler

        endpoint_name = "route_" + re.sub(r"[^A-Za-z0-9_]", "_", route_path).strip("_")
        app.add_url_rule(route_path, endpoint=endpoint_name,
                         view_func=make_handler(fn), methods=["POST"])
    return app


def serve_flask(routes: Routes, *, path: str = "/webhook", host: str = "127.0.0.1",
                port: int = 8000, **kwargs: Any) -> None:
    """Run the Flask dialect locally (development; production: gunicorn)."""
    flask_app(routes, path=path, **kwargs).run(host=host, port=port)


def lambda_handler(routes: Routes, *, path: str = "/webhook",
                   token: Optional[str] = None, auth: Optional[Callable[[Dict[str, Any]], Any]] = None,
                   stream: bool = False) -> Callable[..., Dict[str, Any]]:
    """An AWS Lambda handler (API Gateway proxy format) for the flows.

    Stdlib only — no Mangum needed for the proxy contract:

        handler = lambda_handler({"/triage": triage_flow})
        # in your Lambda entry module:  handler = lambda_handler(routes)

    The event path selects the route (a trailing-path match also
    accepts stage prefixes); the JSON body is the flow input and the
    result maps through the same response contract as HTTP dialects.
    """
    import base64
    import json as _json

    if stream:
        raise CircuitFlowError(
            "lambda_handler does not stream: API Gateway responses are not "
            "server-sent events — use an HTTP dialect (FastAPI/Starlette/Flask) "
            "for streaming, or the plain request/response contract here")
    expected_token = _expected_token(token)
    endpoints = _endpoints(routes, path, stream)

    def respond(status: int, body: Any) -> Dict[str, Any]:
        return {"statusCode": status,
                "headers": {"Content-Type": "application/json"},
                "body": _json.dumps(body)}

    def handler(event: Any, context: Any = None) -> Dict[str, Any]:
        event = event or {}
        headers = {str(k).lower(): v for k, v in (event.get("headers") or {}).items()}
        if expected_token and headers.get("x-circuitflow-token") != expected_token:
            return respond(401, {"error": "unauthorized"})
        route = str(event.get("path") or path)
        fn = endpoints.get(route)
        if fn is None:
            for candidate_path, candidate in endpoints.items():
                if route.endswith(candidate_path):
                    fn = candidate
                    break
        if fn is None:
            return respond(404, {"error": "no route for %s" % route})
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
                                  "path": route, "headers": headers, "body": payload}):
            return respond(401, {"error": "unauthorized"})
        try:
            result = fn(payload)
        except Exception as exc:
            _log.warning("lambda webhook %s flow raised: %s", route, exc)
            return respond(500, {"error": "%s: %s" % (type(exc).__name__, exc)})
        status, body = _normalise_result(result)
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
                stream: bool = False) -> Any:
    """One flow function as a Django view (POST JSON in, JSON out).

    Wire it into the project's urlconf directly or via `django_urls`;
    the view is csrf-exempt (webhooks carry no session cookie) and
    answers the shared contract: token header gate, response-node
    shape honoured, flow exceptions as 500 ``{"error": ...}``.
    """
    django, JsonResponse, _path, csrf_exempt = _django()
    if isinstance(flow_fn, tuple) and not stream:
        raise CircuitFlowError(
            "a (module, entry) tuple route streams runner events and needs "
            "stream=True on this dialect")
    expected_token = _expected_token(token)

    @csrf_exempt
    def view(request: Any) -> Any:
        if request.method != "POST":
            return JsonResponse({"error": "method not allowed"}, status=405)
        if expected_token and request.headers.get("X-CircuitFlow-Token") != expected_token:
            return JsonResponse({"error": "unauthorized"}, status=401)
        try:
            import json as _json
            payload = _json.loads(request.body.decode("utf-8")) if request.body else {}
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {"value": payload}
        if not _authorised(auth, {"method": "POST", "path": getattr(request, "path", ""),
                                  "headers": {k.lower(): v for k, v in request.headers.items()},
                                  "body": payload}):
            return JsonResponse({"error": "unauthorized"}, status=401)
        if stream:
            from django.http import StreamingHttpResponse

            return StreamingHttpResponse(_event_frames(flow_fn, payload),
                                         content_type="text/event-stream")
        try:
            result = flow_fn(payload)
        except Exception as exc:
            _log.warning("django webhook flow raised: %s", exc)
            return JsonResponse(
                {"error": "%s: %s" % (type(exc).__name__, exc)}, status=500)
        status, body = _normalise_result(result)
        return JsonResponse(body, status=status, safe=isinstance(body, dict))

    return view


def django_urls(routes: Routes, *, path: str = "/webhook",
                token: Optional[str] = None, auth: Optional[Callable[[Dict[str, Any]], Any]] = None,
                stream: bool = False) -> list:
    """URLconf entries for the routes — include in the project urls.py.

        # urls.py
        from circuitflow.serve import django_urls
        urlpatterns = [path("api/", include(django_urls({"/triage": triage})))]

    Path converters are not interpreted: route keys are literal paths
    (leading slash optional), matching the other dialects.
    """
    _django_module, _JsonResponse, django_path, _csrf = _django()
    return [
        django_path(route_path.lstrip("/"), django_view(fn, token=token, auth=auth, stream=stream),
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
                  stream: bool = False) -> Any:
    """A Starlette (ASGI) app — FastAPI's engine without its layer.

    Same contract as `build_app`; run under uvicorn/gunicorn ASGI
    workers like any Starlette application.
    """
    Starlette, JSONResponse, Route = _starlette()
    from starlette.responses import StreamingResponse as _StreamingResponse
    expected_token = _expected_token(token)

    async def health(request: Any) -> Any:
        return JSONResponse({"ok": True})

    route_defs = [Route("/health", health, methods=["GET"])]
    for route_path, fn in _endpoints(routes, path, stream).items():
        def make_handler(flow_fn: Callable[..., Any]) -> Callable[..., Any]:
            async def handler(request: Any) -> Any:
                if expected_token and request.headers.get("x-circuitflow-token") != expected_token:
                    return JSONResponse({"error": "unauthorized"}, status_code=401)
                try:
                    payload = await request.json()
                except Exception:
                    payload = {}
                if not isinstance(payload, dict):
                    payload = {"value": payload}
                if not _authorised(auth, {"method": "POST", "path": route_path,
                                          "headers": {k.lower(): v for k, v in request.headers.items()},
                                          "body": payload}):
                    return JSONResponse({"error": "unauthorized"}, status_code=401)
                if stream:
                    return _StreamingResponse(_event_frames(flow_fn, payload),
                                              media_type="text/event-stream")
                try:
                    from starlette.concurrency import run_in_threadpool

                    result = await run_in_threadpool(flow_fn, payload)
                except Exception as exc:
                    _log.warning("starlette webhook %s flow raised: %s", route_path, exc)
                    return JSONResponse(
                        {"error": "%s: %s" % (type(exc).__name__, exc)}, status_code=500)
                status, body = _normalise_result(result)
                return JSONResponse(body, status_code=status)
            return handler

        route_defs.append(Route(route_path, make_handler(fn), methods=["POST"]))
    return Starlette(routes=route_defs)


def stdlib_handler(routes: Routes, *, path: str = "/webhook",
                   token: Optional[str] = None, auth: Optional[Callable[[Dict[str, Any]], Any]] = None,
                   stream: bool = False) -> Any:
    """A zero-dependency `http.server` handler class for the routes.

    For local testing and tiny hosts — no extra installed. Pair with
    `serve_stdlib`, or mount the class in your own HTTPServer.
    """
    import json as _json
    from http.server import BaseHTTPRequestHandler

    expected_token = _expected_token(token)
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
            if expected_token and self.headers.get("X-CircuitFlow-Token") != expected_token:
                self._reply(401, {"error": "unauthorized"})
                return
            route_path = self.path.split("?")[0]
            fn = endpoints.get(route_path)
            if fn is None:
                self._reply(404, {"error": "no route for %s" % route_path})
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
                                      "body": payload}):
                self._reply(401, {"error": "unauthorized"})
                return
            if stream:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                for frame in _event_frames(fn, payload):
                    self.wfile.write(frame.encode("utf-8"))
                    self.wfile.flush()
                return
            try:
                result = fn(payload)
            except Exception as exc:
                _log.warning("stdlib webhook %s flow raised: %s", route_path, exc)
                self._reply(500, {"error": "%s: %s" % (type(exc).__name__, exc)})
                return
            status, body = _normalise_result(result)
            self._reply(status, body)

    return Handler


def serve_stdlib(routes: Routes, *, path: str = "/webhook", host: str = "127.0.0.1",
                 port: int = 8000, token: Optional[str] = None,
                 auth: Optional[Callable[[Dict[str, Any]], Any]] = None,
                 stream: bool = False) -> None:
    """Serve the routes on stdlib http.server, blocking. Local testing."""
    from http.server import ThreadingHTTPServer

    server = ThreadingHTTPServer((host, int(port)),
                                 stdlib_handler(routes, path=path, token=token, auth=auth, stream=stream))
    _log.info("circuitflow stdlib server on http://%s:%d", host, port)
    try:
        server.serve_forever()
    finally:
        server.server_close()


__all__ = ["build_app", "webhook_app", "queue_route", "serve", "flask_app", "serve_flask",
           "lambda_handler", "django_view", "django_urls", "starlette_app",
           "stdlib_handler", "serve_stdlib"]
