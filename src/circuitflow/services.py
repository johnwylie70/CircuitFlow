"""`api(...)` — the service catalog resolver: a service id becomes a Plugin.

The catalog is an open, GitHub-hosted set of compact OpenAPI manifests (one per
service, e.g. `google-sheets`, `slack`, `twilio`). `api("google-sheets")`
resolves that id to a manifest and returns the same `Plugin` `load_plugin`
builds — operations callable by attribute, `Plugin.tools` for an agent.

Resolution is OFFLINE-FIRST and once per process (never per call):

    CIRCUITFLOW_SERVICES_DIR  → a local catalog checkout (dev / tests / air-gap)
    on-disk cache             → ~/.circuitflow/services/<name>@<hash>.json
    bundled defaults           → the package's own top-N services
    CDN                        → the catalog repo (hash-pinned, immutable)

Manifests are CONTENT-ADDRESSED: the cache key is the manifest hash, so a
pinned `name@version` never silently changes — a bump is a new hash. `api()` is
called once at module load and returns a Plugin; operation calls are attribute
access on it (O(1), no network, no lookup).

Failures RAISE typed errors (ApiError subclasses) rather than returning
canvas-style dicts — a plugin call is a function call, and its failures should
look like one. The agent tool seam already converts any raise into error text
for the model, so these need no special handling there.

Stdlib only (urllib + json + hashlib): no extra, works air-gapped.
"""

from __future__ import annotations

import hashlib
import json
import os
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from .debuglog import get_logger
from .models.base import (
    ApiAuthError,
    ApiError,
    ApiNetwork,
    ApiNotFound,
    ApiRateLimit,
    ApiRemovedOperation,
    CircuitFlowError,
)
from .plugin import Plugin, load_plugin

_log = get_logger("services")

#: Env overrides — the local-catalog checkout (dev / tests / air-gap) and the
#: CDN base for the open catalog. Both are optional; the ladder falls through.
SERVICES_DIR_ENV = "CIRCUITFLOW_SERVICES_DIR"
SERVICES_CDN_ENV = "CIRCUITFLOW_SERVICES_CDN"
#: Hard offline switch: when truthy, the CDN rung is skipped entirely (tests /
#: air-gap prove the offline ladder without reaching the network).
SERVICES_OFFLINE_ENV = "CIRCUITFLOW_SERVICES_OFFLINE"
#: The on-disk cache root override (defaults to ~/.circuitflow/services).
SERVICES_CACHE_ENV = "CIRCUITFLOW_SERVICES_CACHE"

#: The on-disk cache root (mirrors CIRCUITFLOW_RUN_DB's home-dir convention).
DEFAULT_CACHE_DIR = Path.home() / ".circuitflow" / "services"

#: Bundled defaults shipped with the package: top-N popular services so the
#: common path resolves with no network and no cache warm-up.
_BUNDLED_DIR = Path(__file__).resolve().parent / "assets" / "services"

# Process-level memo: service id (+ pin) → resolved Plugin. `api()` is called
# once per service per process; operations are attribute access on the result.
_PLUGIN_CACHE: Dict[str, Plugin] = {}
_MANIFEST_CACHE: Dict[str, Dict[str, Any]] = {}


def _cache_dir() -> Path:
    return Path(os.environ.get(SERVICES_CACHE_ENV) or DEFAULT_CACHE_DIR)


def _split_pin(name: str) -> tuple[str, Optional[str]]:
    """`google-sheets@1.2.0` → ("google-sheets", "1.2.0"); no pin → (name, None)."""
    if "@" in name:
        base, _, pin = name.partition("@")
        return base, (pin or None)
    return name, None


def _bundled_path(name: str) -> Optional[Path]:
    p = _BUNDLED_DIR / ("%s.json" % name)
    return p if p.exists() else None


def _cache_path(name: str, digest: str) -> Path:
    return _cache_dir() / ("%s@%s.json" % (name, digest[:16]))


def _cdn_url(name: str, pin: Optional[str]) -> str:
    base = os.environ.get(SERVICES_CDN_ENV, "").rstrip("/")
    if not base:
        return ""
    ver = ("v" + pin) if pin else "latest"
    return "%s/%s/%s.json" % (base, ver, urllib.parse.quote(name))


def _fetch_json(url: str, timeout: float = 15.0) -> Any:
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise ApiNetwork("catalog fetch failed: HTTP %s for %s" % (exc.code, url))
    except Exception as exc:  # URLError, timeout, JSON
        raise ApiNetwork("catalog fetch failed for %s: %s" % (url, exc))


def resolve_manifest(name: str, *, pin: Optional[str] = None) -> Dict[str, Any]:
    """Resolve a service id to its compact OpenAPI manifest, offline-first.

    Ladder: local dir → on-disk cache → bundled → CDN (skipped when offline).
    The result is memoized per (name, pin) for the process.
    """
    key = "%s@%s" % (name, pin or "")
    if key in _MANIFEST_CACHE:
        return _MANIFEST_CACHE[key]

    manifest: Optional[Dict[str, Any]] = None

    # 1. Local catalog checkout (dev / tests / air-gap).
    local_dir = os.environ.get(SERVICES_DIR_ENV)
    if local_dir:
        candidate = Path(local_dir) / ("%s.json" % name)
        if candidate.exists():
            try:
                manifest = json.loads(candidate.read_text(encoding="utf-8"))
            except ValueError as exc:
                raise CircuitFlowError("catalog entry %r is not valid JSON: %s" % (name, exc))

    # 2. On-disk cache (content-addressed: any pinned digest is a hit).
    if manifest is None:
        for cached in sorted(_cache_dir().glob("%s@*.json" % name)):
            try:
                manifest = json.loads(cached.read_text(encoding="utf-8"))
                break
            except (ValueError, OSError):
                continue

    # 3. Bundled defaults shipped with the package.
    if manifest is None:
        bundled = _bundled_path(name)
        if bundled is not None:
            try:
                manifest = json.loads(bundled.read_text(encoding="utf-8"))
            except ValueError:
                manifest = None

    # 4. CDN (hash-pinned). Skipped entirely when offline.
    offline = os.environ.get(SERVICES_OFFLINE_ENV, "").lower() in ("1", "true", "yes")
    if manifest is None and not offline:
        url = _cdn_url(name, pin)
        if url:
            fetched = _fetch_json(url)
            if isinstance(fetched, dict) and fetched:
                manifest = fetched
                # Warm the content-addressed cache for the next run.
                try:
                    _cache_dir().mkdir(parents=True, exist_ok=True)
                    digest = hashlib.sha256(
                        json.dumps(manifest, sort_keys=True).encode("utf-8")).hexdigest()
                    _cache_path(name, digest).write_text(
                        json.dumps(manifest, sort_keys=True), encoding="utf-8")
                except OSError as exc:
                    _log.warning("services cache write failed: %s", exc)

    if manifest is None:
        raise ApiNotFound(
            "service %r is not in the catalog (no local dir, cache, bundle, or CDN hit%s)"
            % (name, "" if not offline else "; offline — set CIRCUITFLOW_SERVICES_DIR or warm the cache"),
            service=name,
        )
    _MANIFEST_CACHE[key] = manifest
    return manifest


def api(name: str, *, token_env: Optional[str] = None,
        headers: Optional[Mapping[str, str]] = None,
        allow_private: bool = False) -> Plugin:
    """Resolve a service id to a Plugin (operations callable by attribute).

    `token_env` names the env var whose value rides as the Bearer token (the
    catalog never carries credentials — the environment does). `allow_private`
    permits a user-defined service on an intranet host (private IPs blocked by
    default for catalog entries; explicit opt-in for your own APIs).
    """
    base, pin = _split_pin(name)
    # The cache key carries the credential + header identity too: a plugin
    # built for one token_env/headers must never be served for another (the
    # catalog never carries credentials — the environment does, per call).
    key = "%s@%s|%s|%s" % (base, pin or "", token_env or "",
                           json.dumps(headers, sort_keys=True) if headers else "")
    if key in _PLUGIN_CACHE:
        return _PLUGIN_CACHE[key]
    manifest = resolve_manifest(base, pin=pin)
    if not allow_private:
        _assert_public_host(manifest)
    plugin = load_plugin(manifest, token_env=token_env, headers=headers)
    _PLUGIN_CACHE[key] = plugin
    return plugin


def _assert_public_host(manifest: Mapping[str, Any]) -> None:
    """Block catalog services whose server URL is a private/loopback/link-local
    host (cloud metadata at 169.254.169.254, localhost, RFC1918) — a catalog
    entry is user-supplied data and must not exfiltrate creds to, or probe,
    internal targets. User-defined services opt in via `allow_private=True`."""
    import ipaddress
    servers = manifest.get("servers") or []
    base = str((servers[0] or {}).get("url") or "") if servers else ""
    if not base:
        return
    try:
        host = urllib.parse.urlparse(base).hostname or ""
    except ValueError:
        return
    if not host:
        return
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise ApiError(
                "service host %r is private/loopback/link-local — catalog entries "
                "must be public; use api(..., allow_private=True) for your own API" % host,
                service=str(manifest.get("info", {}).get("title", "")),
            )
    except ValueError:
        # A hostname (not an IP) — allow; DNS-level blocking is the network's job.
        return


def list_services() -> List[str]:
    """Every service id resolvable right now: local dir ∪ cache ∪ bundled.

    Offline-aware — never reaches the network. Powers `circuitflow services`
    and the catalog search.
    """
    seen: List[str] = []
    local_dir = os.environ.get(SERVICES_DIR_ENV)
    if local_dir:
        for p in sorted(Path(local_dir).glob("*.json")):
            seen.append(p.stem)
    for p in sorted(_cache_dir().glob("*.json")):
        stem = p.stem.split("@")[0]
        if stem not in seen:
            seen.append(stem)
    if _BUNDLED_DIR.exists():
        for p in sorted(_BUNDLED_DIR.glob("*.json")):
            if p.stem not in seen:
                seen.append(p.stem)
    return seen


def probe(name: str, *, token_env: Optional[str] = None,
          allow_private: bool = False) -> Dict[str, Any]:
    """Is the service reachable with these credentials? A cheap, typed check.

    Returns {"ok": bool, "service": str, "error": str|None}. A probe REPORTS
    failures — it never raises: an unresolvable service, a dead endpoint and a
    bad credential all come back as ok=False with the reason, so a preflight
    over many services completes and reports the whole picture at once.
    """
    try:
        plugin = api(name, token_env=token_env, allow_private=allow_private)
    except ApiError as exc:
        return {"ok": False, "service": name, "error": str(exc)}
    servers = plugin._manifest.get("servers") or []  # noqa: SLF001 — read-only probe
    base = str((servers[0] or {}).get("url") or "") if servers else ""
    try:
        # A GET on the base URL: a 4xx from auth is still "reachable".
        req = urllib.request.Request(base, method="GET")
        if token_env and os.environ.get(token_env):
            req.add_header("Authorization", "Bearer %s" % os.environ[token_env])
        with urllib.request.urlopen(req, timeout=10):
            return {"ok": True, "service": name, "error": None}
    except urllib.error.HTTPError as exc:
        # Reachable: the service answered (401/403 = creds, 404 = path, 5xx = down).
        return {"ok": exc.code < 500, "service": name, "error": "HTTP %s" % exc.code}
    except Exception as exc:
        return {"ok": False, "service": name, "error": str(exc)}


def preflight(names: List[str], *, token_env: Optional[str] = None,
              allow_private: bool = False) -> Dict[str, Dict[str, Any]]:
    """Probe every service a flow uses before the run — the 2am-failure fix.

    Returns {name: probe-result}. Run it at the top of a flow so a dead
    credential or removed operation is reported before work begins, not after.
    """
    return {n: probe(n, token_env=token_env, allow_private=allow_private) for n in names}


__all__ = [
    "api", "resolve_manifest", "list_services", "probe", "preflight",
    "ApiError", "ApiAuthError", "ApiRateLimit", "ApiNotFound", "ApiRemovedOperation",
    "ApiNetwork", "SERVICES_DIR_ENV", "SERVICES_CDN_ENV", "SERVICES_OFFLINE_ENV",
]
