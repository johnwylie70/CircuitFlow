"""JSON over urllib, with the provider's failures translated once.

Every adapter talks HTTP through here, so the error vocabulary is identical
whichever wire is behind it: the harness reacts to `ContextOverflow` and
`RateLimit` without caring whether it was an OpenAI-compatible server, Ollama
or something else.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Dict, Mapping, Optional

from .base import (
    AuthError,
    ContextOverflow,
    ModelNotFound,
    ProviderDown,
    RateLimit,
)


def _message_from(detail: str, fallback: str) -> str:
    return " ".join(detail.split())[:400] or str(fallback)


def _classify(
    status: int,
    detail: str,
    reason: Any,
    url: str,
    model: str,
    headers: Optional[Mapping[str, str]] = None,
) -> Exception:
    message = _message_from(detail, reason)
    if status in (401, 403):
        return AuthError(
            "%s rejected the credential — set the provider's API key in the "
            "environment (HTTP %s: %s)" % (url, status, message)
        )
    if status == 429:
        retry_after = None
        raw = (headers or {}).get("Retry-After")
        if raw:
            try:
                retry_after = float(raw)
            except (TypeError, ValueError):
                retry_after = None
        return RateLimit(
            "%s is rate limiting this key (HTTP 429: %s)" % (url, message),
            retry_after=retry_after,
        )
    low = message.lower()
    if status == 404 or ("model" in low and "not found" in low):
        return ModelNotFound(
            "model %r is not available at %s (HTTP %s: %s)"
            % (model, url, status, message)
        )
    if status == 400 and (
        "context" in low or "too long" in low or "maximum context" in low
    ):
        return ContextOverflow(
            "the conversation no longer fits %r (HTTP 400: %s)" % (model, message)
        )
    return ProviderDown("%s failed (HTTP %s: %s)" % (url, status, message))


def request_json(
    url: str,
    payload: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 120.0,
    model: str = "",
) -> Dict[str, Any]:
    """GET when `payload` is None, POST when it is given."""
    body = None
    request_headers = {"Accept": "application/json"}
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    request_headers.update(headers or {})
    request = urllib.request.Request(
        url,
        data=body,
        headers=request_headers,
        method="POST" if body is not None else "GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        try:
            detail = exc.read().decode("utf-8", "replace")
        except Exception:  # pragma: no cover - the body is a courtesy
            detail = ""
        raise _classify(exc.code, detail, exc.reason, url, model, exc.headers) from None
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        raise ProviderDown(
            "cannot reach %s (%s) — check the URL and that the server is running"
            % (url, reason)
        ) from None
    except (TimeoutError, OSError) as exc:
        raise ProviderDown("request to %s failed: %s" % (url, exc)) from None
    try:
        data = json.loads(raw)
    except ValueError:
        raise ProviderDown(
            "%s answered with something that is not JSON: %s"
            % (url, raw[:200].strip())
        ) from None
    if not isinstance(data, dict):
        raise ProviderDown("%s answered with a non-object JSON body" % url)
    return data


def stream_sse_json(url: str, payload: Dict[str, Any],
                    headers: Optional[Dict[str, str]] = None,
                    timeout: float = 120.0, model: str = ""):
    """POST and yield each `data:` JSON payload from a text/event-stream.

    The streaming sibling of request_json: same error classification on
    open, then one parsed object per data line until `[DONE]`/EOF.
    Malformed lines are skipped (providers emit keep-alive comments).
    """
    request_headers = {"Accept": "text/event-stream",
                       "Content-Type": "application/json"}
    request_headers.update(headers or {})
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers=request_headers, method="POST")
    try:
        response = urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        try:
            detail = exc.read().decode("utf-8", "replace")
        except Exception:
            detail = ""
        raise _classify(exc.code, detail, exc.reason, url, model, exc.headers) from None
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        raise ProviderDown(
            "cannot reach %s (%s) — check the URL and that the server is running"
            % (url, reason)) from None
    with response:
        for raw_line in response:
            line = raw_line.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            data_text = line[5:].strip()
            if data_text == "[DONE]":
                break
            if not data_text:
                continue
            try:
                yield json.loads(data_text)
            except ValueError:
                continue
