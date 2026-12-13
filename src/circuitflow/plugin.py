"""The plugin node — an installed plugin's operations as Python callables.

The canvas plugin node runs an installed plugin operation whose
manifest was embedded at drop time (usually OpenAPI-derived).
Standalone, the manifest travels with the program:

    plugin = load_plugin("github-openapi.json", base_url="https://api.github.com",
                         token_env="GITHUB_TOKEN")
    issue = plugin.get_issue(owner="octo", repo="hello", issue_number=3)
    tools = plugin.tools            # same operations as agent Tools

`load_plugin` accepts an OpenAPI dict, a JSON manifest string, a path
to a JSON manifest file, or an https URL to fetch one from. Operations
are callable by attribute (`plugin.<operationId>(...)`) and as Tools
(`plugin.tools`, for an agent's `tools=[...]`). Path parameters are
keyword arguments (missing ones fail by name), remaining keywords
become the query string, and a JSON request body passes as `body=`.
Credentials come from the environment (`token_env` names the variable;
the value rides as a Bearer token) — the file names the plugin, the
environment supplies the secret, as everywhere in this library.

Standard library only (urllib + json): no [plugins] extra needed for
JSON manifests. YAML manifests load with one line of your own —
`load_plugin(yaml.safe_load(text))`. HTTP errors raise a named
CircuitFlowError rather than returning canvas-style error dicts: a
plugin call is a function call, and its failures should look like one.
"""

from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Union

from .debuglog import get_logger
from .models.base import CircuitFlowError
from .nodefns import http as _http
from .tools import Tool

_log = get_logger("plugin")

ManifestLike = Union[Mapping[str, Any], str, Path]


def _load_manifest(source: ManifestLike) -> Dict[str, Any]:
    if isinstance(source, Mapping):
        return dict(source)
    if isinstance(source, Path) or (isinstance(source, str) and source.endswith(".json")
                                      and not source.startswith(("http://", "https://"))):
        try:
            return json.loads(Path(source).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CircuitFlowError("cannot load plugin manifest %r: %s" % (source, exc))
    if isinstance(source, str) and source.startswith(("http://", "https://")):
        try:
            with urllib.request.urlopen(source, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            raise CircuitFlowError("cannot fetch plugin manifest %s: %s" % (source, exc))
    if isinstance(source, str):
        try:
            parsed = json.loads(source)
        except ValueError:
            raise CircuitFlowError(
                "plugin manifest string is not JSON — pass a dict, a .json "
                "path, or an https URL (load YAML yourself and pass the dict)")
        if not isinstance(parsed, dict):
            raise CircuitFlowError("plugin manifest must be a JSON object")
        return parsed
    raise CircuitFlowError("unsupported plugin manifest type: %r" % type(source).__name__)


def _resolve_ref(manifest: Dict[str, Any], value: Any) -> Any:
    """One level of local $ref resolution (#/components/...)."""
    if isinstance(value, dict) and set(value) == {"$ref"}:
        ref = str(value["$ref"])
        if ref.startswith("#/"):
            node: Any = manifest
            try:
                for part in ref[2:].split("/"):
                    node = node[part.replace("~1", "/").replace("~0", "~")]
                return node
            except (KeyError, TypeError):
                _log.warning("plugin manifest: unresolvable $ref %s", ref)
    return value


class Plugin:
    """One plugin's operations, callable by attribute and as Tools."""

    def __init__(self, manifest: Mapping[str, Any], *, base_url: Optional[str] = None,
                 headers: Optional[Mapping[str, str]] = None,
                 token_env: Optional[str] = None) -> None:
        self._manifest: Dict[str, Any] = dict(manifest)
        servers = self._manifest.get("servers") or []
        derived = str(servers[0].get("url") or "") if servers else ""
        self.base_url = (base_url or derived).rstrip("/")
        if not self.base_url:
            raise CircuitFlowError(
                "plugin manifest has no servers[0].url — pass base_url=")
        self._headers = dict(headers or {})
        self._token_env = token_env
        self.operations: Dict[str, Callable[..., Any]] = {}
        self.tools: List[Tool] = []
        self._build()

    # -- construction ------------------------------------------------------

    def _build(self) -> None:
        paths = self._manifest.get("paths") or {}
        if not isinstance(paths, dict) or not paths:
            raise CircuitFlowError("plugin manifest has no paths — not an OpenAPI document?")
        for path, item in paths.items():
            if not isinstance(item, dict):
                continue
            shared = item.get("parameters") or []
            for method, operation in item.items():
                if method.lower() not in ("get", "post", "put", "patch", "delete"):
                    continue
                if not isinstance(operation, dict):
                    continue
                name = str(operation.get("operationId")
                           or ("%s_%s" % (method, path.strip("/").replace("/", "_").replace("{", "").replace("}", ""))))
                fn, tool = self._operation(name, method.upper(), str(path),
                                           shared + list(operation.get("parameters") or []),
                                           operation)
                self.operations[name] = fn
                self.tools.append(tool)

    def _operation(self, name: str, method: str, path: str,
                   raw_params: List[Any], operation: Mapping[str, Any]):
        params: List[Dict[str, Any]] = []
        for raw in raw_params:
            param = _resolve_ref(self._manifest, raw)
            if isinstance(param, dict) and "name" in param:
                params.append({
                    "name": str(param["name"]),
                    "in": str(param.get("in") or "query"),
                    "required": bool(param.get("required")),
                    "schema": _resolve_ref(self._manifest, param.get("schema") or {}),
                })
        body_schema: Any = None
        request_body = _resolve_ref(self._manifest, operation.get("requestBody") or {})
        if isinstance(request_body, dict):
            content = request_body.get("content") or {}
            json_content = content.get("application/json") or {}
            body_schema = _resolve_ref(self._manifest, json_content.get("schema") or {})
            if body_schema == {}:
                body_schema = None
        description = str(operation.get("summary") or operation.get("description") or name)
        base_url, headers, token_env = self.base_url, dict(self._headers), self._token_env

        def call(**kwargs: Any) -> Any:
            remaining = dict(kwargs)
            body = remaining.pop("body", None)
            url_path = path
            query: Dict[str, Any] = {}
            for param in params:
                pname = param["name"]
                if param["in"] == "path":
                    if pname not in remaining:
                        raise CircuitFlowError(
                            "plugin operation %s needs path parameter %r" % (name, pname))
                    url_path = url_path.replace(
                        "{%s}" % pname,
                        urllib.parse.quote(str(remaining.pop(pname)), safe=""))
                elif pname in remaining:
                    value = remaining.pop(pname)
                    if value is not None:
                        query[pname] = value
            if remaining:
                # undeclared keywords are query parameters, canvas-style
                query.update({k: v for k, v in remaining.items() if v is not None})
            url = base_url + url_path
            if query:
                url += "?" + urllib.parse.urlencode(query, doseq=True)
            hdrs = {"Accept": "application/json", **headers}
            if token_env:
                token = os.environ.get(token_env)
                if token:
                    hdrs["Authorization"] = "Bearer %s" % token
            result = _http.request(method, url, body=body, headers=hdrs)
            if isinstance(result, dict) and result.get("error") and result.get("status"):
                raise CircuitFlowError(
                    "plugin operation %s failed: HTTP %s (%s)"
                    % (name, result["status"], result.get("data") or result["error"]))
            return result

        call.__name__ = name
        properties: Dict[str, Any] = {
            p["name"]: (p["schema"] if isinstance(p["schema"], dict) else {})
            for p in params
        }
        if body_schema is not None:
            properties["body"] = body_schema if isinstance(body_schema, dict) else {}
        required = [p["name"] for p in params if p["required"] and p["in"] == "path"]
        tool = Tool(fn=call, name=name, description=description, parameters={
            "type": "object", "properties": properties,
            "required": required + (["body"] if body_schema is not None
                                    and isinstance(request_body, dict)
                                    and request_body.get("required") else []),
        })
        return call, tool

    # -- access ------------------------------------------------------------

    def __getattr__(self, name: str) -> Callable[..., Any]:
        operations = self.__dict__.get("operations") or {}
        if name in operations:
            return operations[name]
        raise AttributeError("plugin has no operation %r (have: %s)"
                             % (name, ", ".join(sorted(operations)) or "none"))


def load_plugin(source: ManifestLike, *, base_url: Optional[str] = None,
                headers: Optional[Mapping[str, str]] = None,
                token_env: Optional[str] = None) -> Plugin:
    """Build a Plugin from an OpenAPI manifest (dict / JSON string / path / URL)."""
    return Plugin(_load_manifest(source), base_url=base_url,
                  headers=headers, token_env=token_env)


__all__ = ["Plugin", "load_plugin"]
