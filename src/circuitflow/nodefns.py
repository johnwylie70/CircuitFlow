"""The node functions — what Circuitry's canvas nodes compile to in Python.

The workflow writer emits plain, idiomatic Python. Most nodes need no
library help at all: a code node is a function, a branch is an `if`, a loop
is a `for`, a Set Variable is a local, a Database node is inline `sqlite3`
(the writer's choice), a Text or Sheet node is a literal. The nodes that
DO need a runtime surface are the ones with side effects or a pause in
them, and they are exactly the family names the writer imports:

    http.post(url, method="GET", body=...)     action node
    gather(branch_fn(input), ...)               fork/join
    wait.seconds(n) / wait.until(iso)           wait node
    file.read(path) / file.write(path, data)    file node
    files.iterate(dir) / files.collect(d, xs)   files node
    save.files(dest, items)                     save node
    ui.confirm() / ui.choice([...]) / ...       ui_* pause nodes
    vectorstore.search(store, query=, top_k=)   vectorstore node
    mcp.tools(server, filter=[...])             mcp node

Everything here is standard library, so a generated file runs anywhere
Python does — `pip install circuitflow` and nothing else. Two honest
divergences from the canvas, both the writer's to close later:

- `wait.seconds(n)` cannot pass the canvas's input through (the emitted
  call carries no value), so it returns the seconds slept. Pass a value:
  `wait.seconds(n, value)` returns it unchanged, canvas-style.
- `gather(...)` collects already-evaluated branch results (the writer
  emits `gather(branch_fn(input), ...)`), so it cannot parallelise after
  the fact. It returns the list, in branch order — the join's output.

Tier-2 node families (image ops, other database engines, messaging,
vision, vectorisation, PDF) live in their own modules — `imgops`,
`database`, `notify`, `vision`, `tovec`, `pdf` — each importing its
backend lazily behind an extra (`circuitflow[images]`, `[db]`, `[docs]`,
`[vision]`, `[tovec]`) and failing with a named error when it is absent.
Display-only canvas nodes (chart, web, 3D, notes…) have no Python
execution meaning and deliberately have no function here.
"""

from __future__ import annotations

import csv
import datetime as _dt
import io
import json
import os
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

from .debuglog import get_logger
from .knowledge import MemoryStore, StoreNotFound, _from_config, passages
from .models.base import CircuitFlowError
from .tools import Tool
from . import parks as _parks

_log = get_logger("nodefns")

PathLike = Union[str, os.PathLike]


# ── env (§17b: {{env.X}} in canvas config is os.environ in Python) ─────────

def env(name: str, default: Optional[str] = None) -> Optional[str]:
    """An environment variable's value, or `default` when unset."""
    return os.environ.get(name, default)


# ── http — the action node ──────────────────────────────────────────────────

def _sleep_backoff(base: float, attempt: int) -> None:
    delay = min(30.0, float(base) * (2 ** (attempt - 1))) if base else 0.0
    if delay > 0:
        time.sleep(delay)


class _Http:
    """`http.post(url, method=..., body=...)` and friends, over urllib.

    A JSON response comes back parsed; anything else comes back as text.
    An HTTP error status does not raise — like the canvas, the flow gets
    ``{"error": ..., "status": ..., "data": ...}`` and decides.
    """

    def __init__(self) -> None:
        self._defaults: Dict[str, Any] = {}

    def configure(self, config: Mapping[str, Any]) -> None:
        """CONFIG defaults: configure({"http": {"retries": 2, "timeout": 10,
        "retry_backoff": 0.5}}) — call-site kwargs always win."""
        http_cfg = (config or {}).get("http") or {}
        self._defaults = {k: http_cfg[k] for k in ("retries", "timeout", "retry_backoff")
                          if k in http_cfg}

    def request(self, method: str, url: str, body: Any = None,
                headers: Optional[Mapping[str, str]] = None,
                timeout: Optional[float] = None, *,
                retries: Optional[int] = None, retry_backoff: Optional[float] = None,
                idempotency_key: Optional[str] = None) -> Any:
        timeout = self._defaults.get("timeout", 30) if timeout is None else timeout
        retries = self._defaults.get("retries", 0) if retries is None else retries
        retry_backoff = (self._defaults.get("retry_backoff", 0.5)
                         if retry_backoff is None else retry_backoff)
        data: Optional[bytes] = None
        hdrs = dict(headers or {})
        if idempotency_key:
            hdrs.setdefault("Idempotency-Key", idempotency_key)
        if body is not None:
            if isinstance(body, (dict, list)):
                data = json.dumps(body).encode("utf-8")
                hdrs.setdefault("Content-Type", "application/json")
            elif isinstance(body, str):
                data = body.encode("utf-8")
            elif isinstance(body, (bytes, bytearray)):
                data = bytes(body)
            else:
                data = str(body).encode("utf-8")
        attempt = 0
        while True:
            req = urllib.request.Request(url, data=data, method=method.upper(), headers=hdrs)
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    raw = resp.read()
                    ctype = resp.headers.get("Content-Type", "")
                break
            except urllib.error.HTTPError as exc:
                text = exc.read().decode("utf-8", "replace") if exc.fp else ""
                _log.warning("http %s %s -> HTTP %s", method.upper(), url, exc.code)
                if attempt < retries and (exc.code == 429 or exc.code >= 500):
                    attempt += 1
                    _sleep_backoff(retry_backoff, attempt)
                    continue
                return {"error": "HTTP %s" % exc.code, "status": exc.code, "data": text}
            except urllib.error.URLError as exc:
                _log.warning("http %s %s failed: %s", method.upper(), url, exc)
                if attempt < retries:
                    attempt += 1
                    _sleep_backoff(retry_backoff, attempt)
                    continue
                return {"error": str(exc), "status": None, "data": ""}
        text = raw.decode("utf-8", "replace")
        if "json" in ctype or text.strip()[:1] in ("{", "["):
            try:
                return json.loads(text)
            except ValueError:
                return text
        return text

    def get(self, url: str, **kwargs: Any) -> Any:
        kwargs.pop("method", None)
        return self.request("GET", url, **kwargs)

    def post(self, url: str, method: str = "POST", body: Any = None, **kwargs: Any) -> Any:
        # The writer always emits http.post(url, method=…, body=…) — the
        # canvas action node's method rides along explicitly.
        return self.request(method, url, body=body, **kwargs)

    def put(self, url: str, body: Any = None, **kwargs: Any) -> Any:
        return self.request("PUT", url, body=body, **kwargs)

    def patch(self, url: str, body: Any = None, **kwargs: Any) -> Any:
        return self.request("PATCH", url, body=body, **kwargs)

    def delete(self, url: str, **kwargs: Any) -> Any:
        return self.request("DELETE", url, **kwargs)


http = _Http()


# ── gather — fork/join ──────────────────────────────────────────────────────

def gather(*values: Any) -> List[Any]:
    """Collect fork branch results, in branch order (the join's output).

    The writer emits already-evaluated results — `gather(a_fn(input),
    b_fn(input))` — so this is a collector, not a scheduler. A coroutine
    reaching here means hand-written code expected asyncio semantics;
    say so instead of silently discarding it.
    """
    out: List[Any] = []
    for value in values:
        if _is_awaitable(value):
            raise CircuitFlowError(
                "gather() was given a coroutine — the writer emits evaluated "
                "branch results (gather(a_fn(input), b_fn(input))); await it yourself"
            )
        out.append(value)
    return out


def _is_awaitable(value: Any) -> bool:
    return hasattr(value, "__await__")


# ── wait — the wait node ────────────────────────────────────────────────────

_UNSET = object()


class _Wait:
    def seconds(self, seconds: float, value: Any = _UNSET) -> Any:
        """Sleep `seconds`, then return `value` (or the seconds, per above)."""
        if seconds and seconds > 0:
            time.sleep(seconds)
        return seconds if value is _UNSET else value

    def until(self, when: Union[str, _dt.datetime], value: Any = _UNSET) -> Any:
        """Sleep until an ISO timestamp (a trailing Z means UTC)."""
        if isinstance(when, str):
            target = _dt.datetime.fromisoformat(when.replace("Z", "+00:00"))
        else:
            target = when
        now = _dt.datetime.now(target.tzinfo) if target.tzinfo else _dt.datetime.now()
        delay = (target - now).total_seconds()
        if delay > 0:
            time.sleep(delay)
        return when if value is _UNSET else value


wait = _Wait()


# ── file / files / save — pathlib, honestly shaped ─────────────────────────

class _File:
    def read(self, path: PathLike, encoding: str = "utf-8") -> str:
        return Path(path).read_text(encoding=encoding)

    def write(self, path: PathLike, data: Any, encoding: str = "utf-8") -> Any:
        """Write `data` (text, bytes, or JSON-able) and return it unchanged —
        the canvas write node's pass-through output."""
        target = Path(path)
        if target.parent and str(target.parent) not in ("", "."):
            target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, (bytes, bytearray)):
            target.write_bytes(bytes(data))
        elif isinstance(data, str):
            target.write_text(data, encoding=encoding)
        else:
            target.write_text(json.dumps(data, default=str), encoding=encoding)
        return data


file = _File()


def _descriptor(path: Path) -> Dict[str, Any]:
    stat = path.stat()
    return {
        "path": str(path),
        "name": path.name,
        "size": stat.st_size,
        "modified": _dt.datetime.fromtimestamp(stat.st_mtime, _dt.timezone.utc)
        .isoformat(),
    }


def _is_dataset(items: Any) -> bool:
    """A tabular array (rows of lists/dicts without file identity) saves as
    ONE dataset file — the canvas save node's rule."""
    if not isinstance(items, (list, tuple)) or not items:
        return False
    def tabular(item: Any) -> bool:
        if isinstance(item, (list, tuple)):
            return True
        return isinstance(item, dict) and not any(
            k in item for k in ("path", "name", "filename", "content", "imageData"))
    return all(tabular(i) for i in items)


def _item_content(item: Any) -> Tuple[Optional[str], Any]:
    """(filename or None, content) for one save/collect item."""
    if isinstance(item, (bytes, bytearray)):
        return None, bytes(item)
    if isinstance(item, str):
        return None, item
    if isinstance(item, dict):
        name = item.get("name") or item.get("filename")
        if not name and item.get("path"):
            name = Path(str(item["path"])).name
        for key in ("content", "data", "value", "text", "imageData"):
            if key in item and item[key] is not None:
                return name, item[key]
        if item.get("path") and Path(str(item["path"])).exists():
            return name, Path(str(item["path"])).read_bytes()
        return name, _UNSET
    return None, item


def _decode_data_url(text: str) -> bytes:
    import base64

    header, _, payload = text.partition(",")
    return base64.b64decode(payload) if header.startswith("data:") else text.encode("utf-8")


def _write_items(destination: PathLike, items: Any) -> Dict[str, Any]:
    dest = Path(destination)
    dest.mkdir(parents=True, exist_ok=True)
    result: Dict[str, Any] = {
        "success": True, "written": 0, "skipped": 0,
        "paths": [], "destination": str(dest), "errors": [],
    }

    def record_error(message: str) -> None:
        result["success"] = False
        result["skipped"] += 1
        result["errors"].append(message)

    if _is_dataset(items):
        target = dest / "dataset.csv"
        try:
            with target.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                rows = list(items)
                if rows and isinstance(rows[0], dict):
                    keys: List[str] = []
                    for row in rows:
                        for key in row:
                            if key not in keys:
                                keys.append(key)
                    writer.writerow(keys)
                    for row in rows:
                        writer.writerow([row.get(k, "") for k in keys])
                else:
                    for row in rows:
                        writer.writerow(list(row))
            result["written"] += 1
            result["paths"].append(str(target))
        except OSError as exc:
            record_error("dataset.csv: %s" % exc)
        return result

    if not isinstance(items, (list, tuple)):
        items = [items]
    for index, item in enumerate(items, 1):
        name, content = _item_content(item)
        if content is _UNSET:
            record_error("item %d: no content and no readable source file" % index)
            continue
        if not name:
            ext = "bin" if isinstance(content, (bytes, bytearray)) else (
                "json" if isinstance(content, (dict, list)) else "txt")
            name = "item_%03d.%s" % (index, ext)
        target = dest / Path(name).name
        try:
            if isinstance(content, (bytes, bytearray)):
                target.write_bytes(bytes(content))
            elif isinstance(content, str) and content.startswith("data:"):
                target.write_bytes(_decode_data_url(content))
            elif isinstance(content, str):
                target.write_text(content, encoding="utf-8")
            else:
                target.write_text(json.dumps(content, default=str), encoding="utf-8")
            result["written"] += 1
            result["paths"].append(str(target))
        except OSError as exc:
            record_error("%s: %s" % (name, exc))
    return result


class _Files:
    def iterate(self, directory: PathLike) -> List[Dict[str, Any]]:
        """Top-level files of a folder, as descriptors — a loop's iterable."""
        base = Path(directory)
        return [_descriptor(p) for p in sorted(base.iterdir(), key=lambda p: p.name)
                if p.is_file()]

    def collect(self, destination: PathLike, items: Any) -> Dict[str, Any]:
        result = _write_items(destination, items)
        return {"type": "files", **result}


files = _Files()


class _Save:
    def files(self, destination: PathLike, items: Any) -> Dict[str, Any]:
        """Write upstream items under `destination`, mirroring source names
        where items carry them. Returns the canvas save shape."""
        result = _write_items(destination, items)
        return {"type": "save", **result}


save = _Save()


# ── ui — the pause nodes, as terminal prompts ───────────────────────────────

def _headless() -> bool:
    """No terminal to ask on: the canvas's headless auto-decide rule."""
    if os.environ.get("CIRCUITFLOW_HEADLESS", "").lower() in ("1", "true", "yes"):
        return True
    try:
        return not sys.stdin.isatty()
    except Exception:
        return True


class _Ui:
    """One call, three renderings (§21): terminal here, dialog in the
    editor, page widgets on web deploy. Headless runs auto-decide instead
    of blocking: confirm→True, choice→first option, form→defaults,
    file→None."""

    def message(self, text: Any = "") -> None:
        print(str(text))
        return None

    def confirm(self, prompt: str = "Confirm?") -> bool:
        handled, answer = _parks.consume("confirm", {"prompt": prompt})
        if handled:
            return bool(answer)
        if _headless():
            return True
        try:
            answer = input("%s [y/N] " % prompt).strip().lower()
        except EOFError:
            return True
        return answer in ("y", "yes")

    def choice(self, options: Sequence[Any], prompt: str = "Choose one") -> Any:
        options = list(options)
        if not options:
            raise CircuitFlowError("ui.choice() needs at least one option")
        handled, answer = _parks.consume("choice", {"prompt": prompt, "options": list(options)})
        if handled:
            if answer not in options:
                raise CircuitFlowError("ui.choice() replayed answer %r is not one of %r" % (answer, options))
            return answer
        if _headless():
            return options[0]
        for i, option in enumerate(options, 1):
            print("  %d. %s" % (i, option))
        while True:
            try:
                answer = input("%s [1-%d]: " % (prompt, len(options))).strip()
            except EOFError:
                return options[0]
            if answer.isdigit() and 1 <= int(answer) <= len(options):
                return options[int(answer) - 1]
            if answer in options:
                return answer

    def form(self, fields: Sequence[Any], prompt: str = "") -> Dict[str, Any]:
        specs: List[Tuple[str, str, Any]] = []
        for field in fields or ():
            if isinstance(field, dict):
                specs.append((str(field.get("name") or field.get("label") or "field"),
                              str(field.get("label") or field.get("name") or "field"),
                              field.get("default", "")))
            else:
                specs.append((str(field), str(field), ""))
        handled, answer = _parks.consume("form", {"prompt": prompt, "fields": [{"name": n, "label": l, "default": d} for n, l, d in specs]})
        if handled:
            merged = {name: default for name, _label, default in specs}
            if isinstance(answer, dict):
                merged.update(answer)
            return merged
        if _headless():
            return {name: default for name, _label, default in specs}
        if prompt:
            print(prompt)
        answers: Dict[str, Any] = {}
        for name, label, default in specs:
            try:
                entered = input("%s: " % label).strip()
            except EOFError:
                entered = ""
            answers[name] = entered or default
        return answers

    def file(self, prompt: str = "File path") -> Optional[str]:
        handled, answer = _parks.consume("file", {"prompt": prompt})
        if handled:
            return None if answer is None else str(answer)
        if _headless():
            return None
        try:
            entered = input("%s: " % prompt).strip()
        except EOFError:
            return None
        return entered or None


ui = _Ui()


# ── vectorstore — named stores (the vectorstore node, as a step) ───────────

class _Vectorstore:
    """Resolve a store by name and search it.

    Resolution order: an object registered with `register(name, store)`,
    then CONFIG["stores"] supplied via `configure(config)` (the
    knowledge engine table), then a named StoreNotFound — never a silent
    empty result. Attached stores (knowledge= on @agent) are a separate,
    declarative path; this is the store CALLED as a step.
    """

    def __init__(self) -> None:
        self._registered: Dict[str, Any] = {}
        self._config: Mapping[str, Any] = {}

    def register(self, name: str, store: Any) -> Any:
        if isinstance(store, (list, tuple)) and all(isinstance(d, str) for d in store):
            store = MemoryStore(name, list(store))
        self._registered[name] = store
        return store

    def configure(self, config: Mapping[str, Any]) -> None:
        self._config = config or {}

    def get(self, name: str) -> Any:
        if name in self._registered:
            return self._registered[name]
        return _from_config(name, self._config)

    def search(self, store: str, query: Any = None, top_k: int = 3) -> Dict[str, Any]:
        resolved = self.get(store)
        chunks = resolved.search("" if query is None else str(query), top_k)
        return {
            "context": passages(chunks),
            "chunks": [{"text": c.text, "source": c.source, "score": c.score}
                       for c in chunks],
            "storeName": store,
        }


vectorstore = _Vectorstore()


# ── mcp — external MCP servers' tools, over stdio JSON-RPC ─────────────────

class _McpClient:
    """A minimal stdio MCP client: initialize → tools/list → tools/call.

    Newline-delimited JSON-RPC 2.0, standard library only. One server
    process per client; requests are serialized under a lock.
    """

    def __init__(self, command: Sequence[str], env_extra: Optional[Mapping[str, str]] = None,
                 cwd: Optional[str] = None) -> None:
        full_env = {**os.environ, **dict(env_extra or {})}
        self._proc = subprocess.Popen(
            list(command), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, bufsize=1, env=full_env, cwd=cwd,
        )
        self._lock = threading.Lock()
        self._next_id = 0
        self._request("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "circuitflow", "version": "0.1.0"},
        })
        self._notify("notifications/initialized")

    def _send(self, payload: Dict[str, Any]) -> None:
        assert self._proc.stdin is not None
        self._proc.stdin.write(json.dumps(payload) + "\n")
        self._proc.stdin.flush()

    def _recv_for(self, request_id: int) -> Dict[str, Any]:
        assert self._proc.stdout is not None
        while True:
            line = self._proc.stdout.readline()
            if not line:
                raise CircuitFlowError("MCP server exited while awaiting response %s" % request_id)
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except ValueError:
                continue  # a server's log line on stdout; not protocol
            if message.get("id") != request_id:
                continue  # notification or another request; not ours
            if "error" in message:
                raise CircuitFlowError("MCP error: %s" % message["error"])
            return message.get("result") or {}

    def _request(self, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            self._next_id += 1
            request_id = self._next_id
            self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
            return self._recv_for(request_id)

    def _notify(self, method: str) -> None:
        self._send({"jsonrpc": "2.0", "method": method})

    def list_tools(self) -> List[Dict[str, Any]]:
        result = self._request("tools/list", {})
        return list(result.get("tools") or [])

    def call_tool(self, name: str, arguments: Mapping[str, Any]) -> Any:
        result = self._request("tools/call", {"name": name, "arguments": dict(arguments)})
        if result.get("isError"):
            raise CircuitFlowError("MCP tool %s failed: %s" % (name, _tool_text(result)))
        if isinstance(result.get("structuredContent"), (dict, list)):
            return result["structuredContent"]
        return _tool_text(result)

    def close(self) -> None:
        try:
            if self._proc.stdin:
                self._proc.stdin.close()
            self._proc.terminate()
            self._proc.wait(timeout=5)
        except Exception:
            try:
                self._proc.kill()
            except Exception:
                pass


class _McpHttpClient:
    """MCP over Streamable HTTP: one JSON-RPC POST per message, stdlib only.

    The remote sibling of `_McpClient`: initialize (capturing any
    `Mcp-Session-Id`), then tools/list and tools/call as POSTs.
    Responses may be plain JSON or an SSE stream whose `data:` frames
    carry the JSON-RPC reply — both are read.
    """

    def __init__(self, url: str, headers: Optional[Mapping[str, str]] = None) -> None:
        self._url = url
        self._headers = dict(headers or {})
        self._session_id: Optional[str] = None
        self._next_id = 0
        self._lock = threading.Lock()
        self._request("initialize", {
            "protocolVersion": "2024-11-05", "capabilities": {},
            "clientInfo": {"name": "circuitflow", "version": "1.0.0"}})
        self._notify("notifications/initialized")

    def _post(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        headers = {"Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream",
                   **self._headers}
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        request = urllib.request.Request(
            self._url, data=json.dumps(payload).encode("utf-8"),
            headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                session = response.headers.get("Mcp-Session-Id")
                if session:
                    self._session_id = session
                raw = response.read().decode("utf-8", "replace")
                ctype = response.headers.get("Content-Type", "")
        except urllib.error.URLError as exc:
            raise CircuitFlowError(
                "MCP server at %s unreachable: %s" % (self._url, exc)) from exc
        if not raw.strip():
            return {}
        if "text/event-stream" in ctype:
            result: Dict[str, Any] = {}
            for line in raw.splitlines():
                if line.startswith("data:"):
                    try:
                        result = json.loads(line[5:].strip())
                    except ValueError:
                        continue
            return result
        try:
            return json.loads(raw)
        except ValueError:
            raise CircuitFlowError(
                "MCP server at %s answered non-JSON: %s" % (self._url, raw[:200]))

    def _request(self, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            self._next_id += 1
            request_id = self._next_id
            reply = self._post({"jsonrpc": "2.0", "id": request_id,
                                "method": method, "params": params})
            if reply.get("id") not in (None, request_id):
                return {}
            if "error" in reply:
                raise CircuitFlowError("MCP error: %s" % reply["error"])
            return reply.get("result") or {}

    def _notify(self, method: str) -> None:
        try:
            self._post({"jsonrpc": "2.0", "method": method})
        except Exception:
            pass  # initialized notification is best-effort over HTTP

    def list_tools(self) -> List[Dict[str, Any]]:
        return list(self._request("tools/list", {}).get("tools") or [])

    def call_tool(self, name: str, arguments: Mapping[str, Any]) -> Any:
        result = self._request("tools/call", {"name": name, "arguments": dict(arguments)})
        if result.get("isError"):
            raise CircuitFlowError("MCP tool %s failed: %s" % (name, _tool_text(result)))
        if isinstance(result.get("structuredContent"), (dict, list)):
            return result["structuredContent"]
        return _tool_text(result)

    def close(self) -> None:
        pass


def _tool_text(result: Mapping[str, Any]) -> Any:
    content = result.get("content") or []
    texts = [part.get("text", "") for part in content
             if isinstance(part, dict) and part.get("type") == "text"]
    if texts and len(texts) == len(content):
        return "\n".join(t for t in texts if t)
    return content


class _Mcp:
    """`mcp.tools(server_id, filter=[...])` → the server's tools as Tools.

    A server id names a command registered by the program
    (`register_server(id, command=[...])`), by CONFIG
    (`configure({"servers": {id: {"command": [...], "env": {...}}}})`),
    or by the CIRCUITFLOW_MCP_SERVERS environment JSON (same shape).
    An unknown id fails by name — the canvas's global-settings registry
    does not exist standalone, and guessing a command would be worse.
    """

    def __init__(self) -> None:
        self._servers: Dict[str, Dict[str, Any]] = {}
        self._clients: List[_McpClient] = []

    def register_server(self, server_id: str, command: Optional[Sequence[str]] = None,
                        env_extra: Optional[Mapping[str, str]] = None,
                        cwd: Optional[str] = None, *,
                        url: Optional[str] = None,
                        headers: Optional[Mapping[str, str]] = None,
                        token_env: Optional[str] = None) -> None:
        """Register by stdio `command=` (default) or remote `url=` (Streamable HTTP)."""
        self._servers[server_id] = {
            "command": list(command or []), "env": dict(env_extra or {}), "cwd": cwd,
            "url": url, "headers": dict(headers or {}), "token_env": token_env}

    def configure(self, config: Mapping[str, Any]) -> None:
        for server_id, spec in ((config or {}).get("servers") or {}).items():
            self._servers[str(server_id)] = {
                "command": list(spec.get("command") or []),
                "env": dict(spec.get("env") or {}),
                "cwd": spec.get("cwd"),
                "url": spec.get("url"),
                "headers": dict(spec.get("headers") or {}),
                "token_env": spec.get("token_env"),
            }

    def _spec(self, server_id: str) -> Dict[str, Any]:
        if server_id in self._servers:
            return self._servers[server_id]
        raw = os.environ.get("CIRCUITFLOW_MCP_SERVERS")
        if raw:
            try:
                parsed = json.loads(raw)
            except ValueError:
                parsed = {}
            spec = (parsed.get("servers") or parsed).get(server_id)
            if isinstance(spec, dict) and (spec.get("command") or spec.get("url")):
                return {"command": list(spec.get("command") or []),
                        "env": dict(spec.get("env") or {}), "cwd": spec.get("cwd"),
                        "url": spec.get("url"),
                        "headers": dict(spec.get("headers") or {}),
                        "token_env": spec.get("token_env")}
        raise CircuitFlowError(
            "MCP server %r is not registered — mcp.register_server(%r, "
            "command=[...]), mcp.configure({\"servers\": {...}}), or the "
            "CIRCUITFLOW_MCP_SERVERS environment variable names it" % (server_id, server_id))

    def tools(self, server_id: str, filter: Optional[Sequence[str]] = None) -> List[Tool]:
        spec = self._spec(server_id)
        if spec.get("url"):
            headers = dict(spec.get("headers") or {})
            token_env = spec.get("token_env")
            if token_env and os.environ.get(str(token_env)):
                headers.setdefault("Authorization",
                                   "Bearer " + os.environ[str(token_env)])
            client = _McpHttpClient(str(spec["url"]), headers)  # type: ignore[assignment]
        elif spec.get("command"):
            client = _McpClient(spec["command"], spec.get("env"), spec.get("cwd"))  # type: ignore[assignment]
        else:
            raise CircuitFlowError(
                "MCP server %r has neither command nor url" % server_id)
        self._clients.append(client)
        wanted = set(filter) if filter else None
        tools: List[Tool] = []
        for advertised in client.list_tools():
            name = str(advertised.get("name") or "")
            if not name or (wanted is not None and name not in wanted):
                continue
            def make_call(tool_name: str) -> Callable[..., Any]:
                def call(**arguments: Any) -> Any:
                    return client.call_tool(tool_name, arguments)
                call.__name__ = tool_name
                return call
            tools.append(Tool(
                fn=make_call(name), name=name,
                description=str(advertised.get("description") or ""),
                parameters=advertised.get("inputSchema"),
            ))
        return tools

    def serve_stdio(self, tools, stdin=None, stdout=None) -> None:
        """Serve tools as an MCP server over stdio JSON-RPC (blocking).

        The mirror of `tools()`: where `tools(server_id)` consumes an
        external server, this exposes YOUR functions as one — any MCP
        client (ours included) can then call them:

            from circuitflow import mcp

            mcp.serve_stdio([lookup_order, refund])   # blocks; IDEs spawn this

        `tools` takes plain functions, `Tool` specs, or a toolset.
        Protocol subset, deliberately: initialize, tools/list,
        tools/call, ping — newline-delimited JSON-RPC, stdlib only.
        """
        import sys as _sys

        from .tools import as_tools

        offered = as_tools(list(tools))
        by_name = {t.tool_name: t for t in offered}
        src = stdin if stdin is not None else _sys.stdin
        dst = stdout if stdout is not None else _sys.stdout

        def send(payload: Dict[str, Any]) -> None:
            dst.write(json.dumps(payload) + "\n")
            dst.flush()

        def schema_for(tool) -> Dict[str, Any]:
            from .agent import schema_for_tool

            fn_schema = schema_for_tool(tool)["function"]
            return {"name": tool.tool_name,
                    "description": fn_schema.get("description", ""),
                    "inputSchema": fn_schema.get("parameters")
                    or {"type": "object", "properties": {}}}

        for line in src:
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except ValueError:
                continue  # not protocol; a server's stdout stays clean
            method = message.get("method")
            request_id = message.get("id")
            params = message.get("params") or {}
            if method == "initialize":
                send({"jsonrpc": "2.0", "id": request_id, "result": {
                    "protocolVersion": params.get("protocolVersion") or "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "circuitflow", "version": "1.0.0"}}})
            elif method == "ping":
                send({"jsonrpc": "2.0", "id": request_id, "result": {}})
            elif method == "tools/list":
                send({"jsonrpc": "2.0", "id": request_id,
                      "result": {"tools": [schema_for(t) for t in offered]}})
            elif method == "tools/call":
                name = str(params.get("name") or "")
                tool = by_name.get(name)
                if tool is None:
                    send({"jsonrpc": "2.0", "id": request_id, "error": {
                        "code": -32602, "message": "unknown tool %r" % name}})
                    continue
                try:
                    result = tool.fn(**dict(params.get("arguments") or {}))
                except Exception as exc:
                    send({"jsonrpc": "2.0", "id": request_id, "result": {
                        "isError": True,
                        "content": [{"type": "text",
                                     "text": "%s: %s" % (type(exc).__name__, exc)}]}})
                    continue
                text = result if isinstance(result, str) else json.dumps(result, default=str)
                reply_result: Dict[str, Any] = {
                    "content": [{"type": "text", "text": text}]}
                if isinstance(result, (dict, list)):
                    reply_result["structuredContent"] = result
                send({"jsonrpc": "2.0", "id": request_id, "result": reply_result})
            elif request_id is not None:
                send({"jsonrpc": "2.0", "id": request_id, "error": {
                    "code": -32601, "message": "method not supported: %s" % method}})

    def close_all(self) -> None:
        for client in self._clients:
            client.close()
        self._clients.clear()


mcp = _Mcp()


# ── store — the @store/@tool branch-head contract ──────────────────────────

def store(fn: Optional[Callable] = None, *, name: Optional[str] = None) -> Any:
    """Mark a function as a store-shaped branch head.

    The writer emits `@store` over a fork branch whose head is a
    vectorstore node, so the parse can re-type the gather call site from
    the decorator. Inert marker, like @flow: the body (a vectorstore
    search) is the behaviour; the decorator is the editor's signal.
    """

    def mark(function: Callable) -> Callable:
        setattr(function, "__circuitflow_store__", {"name": name or function.__name__})
        return function

    return mark(fn) if fn is not None else mark


# ── schedule — the trigger node's decorator (§10: trigger → @schedule) ─────

def schedule(fn: Optional[Callable] = None, *, cron: Optional[str] = None,
             every: Optional[float] = None, daily: Optional[str] = None,
             tz: Optional[str] = None, alert: Optional[Callable] = None) -> Any:
    """Mark a function as timer-triggered: `@schedule(cron="0 9 * * *")`,
    `@schedule(every=60)` (seconds), or `@schedule(daily="09:30")`.

    `tz` anchors cron/daily wall-clock times to a zone (e.g.
    `tz="America/New_York"`); `every` is zone-independent. `alert` is
    called with `{"name", "error"|"late_seconds"}` when the job raises or
    fires more than twice its own interval late.
    """
    given = [cron is not None, every is not None, daily is not None]
    if sum(given) != 1:
        raise ValueError("schedule() takes exactly one of cron=, every=, daily=")
    if daily is not None:
        hour, _, minute = daily.partition(":")
        cron = "%d %d * * *" % (int(minute or 0), int(hour or 0))
    spec: Dict[str, Any] = ({"every": float(every)} if every is not None
                            else {"cron": cron})
    if tz is not None:
        try:
            import zoneinfo
            zoneinfo.ZoneInfo(tz)          # validate the name at decoration
        except Exception as exc:
            raise ValueError("schedule() tz %r is not a valid zone: %s" % (tz, exc))
        spec["tz"] = str(tz)
    if alert is not None:
        spec["alert"] = alert

    def mark(function: Callable) -> Callable:
        setattr(function, "__circuitflow_schedule__", spec)
        return function

    if fn is not None:
        return mark(fn)
    # Bare `schedule(cron=…)` also carries its spec, so next_run() reads it.
    setattr(mark, "__circuitflow_schedule__", spec)
    return mark


def _cron_field_matches(field: str, value: int, lo: int, hi: int) -> bool:
    for part in field.split(","):
        step = 1
        if "/" in part:
            part, _, step_text = part.partition("/")
            step = int(step_text)
        if part == "*":
            candidates = range(lo, hi + 1, step)
        elif "-" in part:
            a_text, _, b_text = part.partition("-")
            candidates = range(int(a_text), int(b_text) + 1, step)
        else:
            candidates = (int(part),)
        if value in candidates:
            return True
    return False


def next_run(spec_or_fn: Any, after: Optional[_dt.datetime] = None) -> _dt.datetime:
    """The next fire time strictly after `after` (default: now).

    `every` specs are phase-less (after + interval). Cron supports the
    `*`, list, range and step forms; day-of-month and day-of-week both
    must match (AND semantics), dow 0=Sunday.
    """
    spec = getattr(spec_or_fn, "__circuitflow_schedule__", spec_or_fn)
    if not isinstance(spec, dict):
        raise CircuitFlowError("next_run() needs a schedule spec or a @schedule function")
    start = after or _dt.datetime.now()
    if "every" in spec:
        return start + _dt.timedelta(seconds=float(spec["every"]))
    fields = str(spec.get("cron") or "").split()
    if len(fields) != 5:
        raise CircuitFlowError("cron spec needs 5 fields: %r" % spec.get("cron"))
    minute_f, hour_f, dom_f, month_f, dow_f = fields
    candidate = start.replace(second=0, microsecond=0) + _dt.timedelta(minutes=1)
    deadline = candidate + _dt.timedelta(days=366)
    while candidate <= deadline:
        cron_dow = (candidate.weekday() + 1) % 7
        if (_cron_field_matches(minute_f, candidate.minute, 0, 59)
                and _cron_field_matches(hour_f, candidate.hour, 0, 23)
                and _cron_field_matches(dom_f, candidate.day, 1, 31)
                and _cron_field_matches(month_f, candidate.month, 1, 12)
                and _cron_field_matches(dow_f, cron_dow, 0, 6)):
            return candidate
        candidate += _dt.timedelta(minutes=1)
    raise CircuitFlowError("cron %r has no fire time within a year" % spec.get("cron"))


__all__ = [
    "http", "gather", "wait", "file", "files", "save", "ui",
    "vectorstore", "mcp", "env", "schedule", "next_run", "store",
]
