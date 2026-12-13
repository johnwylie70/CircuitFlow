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

Three dialects share the contract (§22.11 decided set — FastAPI first,
then Flask, then Lambda; the deploy *bundles* stay deferred P3 per
§22.11b, these wrappers are cloud-neutral source):

- FastAPI: `build_app` / `webhook_app` / `serve` (uvicorn).
- Flask: `flask_app` — a WSGI app object; run it with gunicorn
  (`gunicorn 'module:flask_app(routes)'`) or `serve_flask` for local dev.
- Lambda: `lambda_handler(routes)` — an API Gateway proxy-format
  handler ready for `aws-lambda-py`; routes by the event path.

FastAPI/uvicorn (`circuitflow[serve]`) and Flask (`circuitflow[flask]`)
are lazy extras; importing this module pulls nothing, building
without them fails naming the extra, and the Lambda dialect needs
nothing extra at all.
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


def _endpoints(routes: Routes, path: str) -> Dict[str, Callable[..., Any]]:
    return {path: routes} if callable(routes) else dict(routes)  # type: ignore[arg-type]


def build_app(routes: Routes, *, path: str = "/webhook", title: str = "CircuitFlow",
              token: Optional[str] = None) -> Any:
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

    endpoints = _endpoints(routes, path)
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
                try:
                    result = flow_fn(payload)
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
              token: Optional[str] = None) -> Any:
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

    for route_path, fn in _endpoints(routes, path).items():
        def make_handler(flow_fn: Callable[..., Any]) -> Callable[..., Any]:
            def handler() -> Any:
                if expected_token and flask.request.headers.get("X-CircuitFlow-Token") != expected_token:
                    return flask.jsonify({"error": "unauthorized"}), 401
                payload = flask.request.get_json(silent=True) or {}
                if not isinstance(payload, dict):
                    payload = {"value": payload}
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
                   token: Optional[str] = None) -> Callable[..., Dict[str, Any]]:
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

    expected_token = _expected_token(token)
    endpoints = _endpoints(routes, path)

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
        try:
            result = fn(payload)
        except Exception as exc:
            _log.warning("lambda webhook %s flow raised: %s", route, exc)
            return respond(500, {"error": "%s: %s" % (type(exc).__name__, exc)})
        status, body = _normalise_result(result)
        return respond(status, body)

    return handler


__all__ = ["build_app", "webhook_app", "serve", "flask_app", "serve_flask", "lambda_handler"]
