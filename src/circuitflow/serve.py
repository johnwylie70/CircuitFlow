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

FastAPI and uvicorn are lazy extras: importing this module pulls
nothing, and building an app without them fails naming the extra.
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


def _respond(JSONResponse: Any, result: Any):
    if isinstance(result, dict) and ("body" in result or "statusCode" in result):
        status = int(result.get("statusCode", 200))
        body = result.get("body", {})
        if not isinstance(body, (dict, list)):
            body = {"body": body}
        return JSONResponse(body, status_code=status)
    if isinstance(result, (dict, list)):
        return JSONResponse(result)
    return JSONResponse({"result": result})


def build_app(routes: Routes, *, path: str = "/webhook", title: str = "CircuitFlow",
              token: Optional[str] = None) -> Any:
    """A FastAPI app exposing each route path as a POST webhook endpoint.

    `routes` is either one flow function (mounted at `path`) or a
    ``{"/path": flow_fn}`` mapping. Returns the FastAPI app (unrun).
    """
    fastapi, JSONResponse = _framework()
    expected_token = token if token is not None else os.environ.get("CIRCUITFLOW_WEBHOOK_TOKEN")
    app = fastapi.FastAPI(title=title)

    @app.get("/health")
    def health() -> Dict[str, bool]:
        return {"ok": True}

    endpoints: Dict[str, Callable[..., Any]] = (
        {path: routes} if callable(routes) else dict(routes))  # type: ignore[arg-type]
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


__all__ = ["build_app", "webhook_app", "serve"]
