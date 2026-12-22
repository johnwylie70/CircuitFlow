"""`api(...)` — the service catalog resolver: local-dir ladder, offline mode,
probes, and the private-host guard. Mirrors test_plugin.py's local-server style.
"""

from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from circuitflow import services
from circuitflow.models.base import ApiError, ApiNetwork, ApiNotFound
from circuitflow.services import api, list_services, preflight, probe, resolve_manifest


MINIMAL_MANIFEST = {
    "openapi": "3.0.0",
    "info": {"title": "Echo", "version": "1"},
    "servers": [{"url": "http://127.0.0.1:%d"}],  # filled per-test
    "paths": {
        "/echo": {
            "get": {"operationId": "echo", "summary": "Echo back"},
        },
    },
}


class Handler(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        type(self).seen.append(self.path)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"ok": True, "path": self.path}).encode())


@pytest.fixture
def server():
    Handler.seen = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()


@pytest.fixture
def catalog(tmp_path, server, monkeypatch):
    """A local catalog dir (the dev / air-gapped rung) with one service."""
    d = tmp_path / "catalog"
    d.mkdir()
    manifest = json.loads(json.dumps(MINIMAL_MANIFEST))
    manifest["servers"][0]["url"] = "http://127.0.0.1:%d" % server
    (d / "echo.json").write_text(json.dumps(manifest))
    monkeypatch.setenv(services.SERVICES_DIR_ENV, str(d))
    # Isolate the process memo + cache so each test resolves fresh.
    services._PLUGIN_CACHE.clear()
    services._MANIFEST_CACHE.clear()
    monkeypatch.setenv(services.SERVICES_CACHE_ENV, str(tmp_path / "cache"))
    return d


def test_local_dir_resolves_and_calls(server, catalog):
    # The test server is on loopback — the SSRF guard blocks it for catalog
    # entries, so a local/dev fixture opts in via allow_private (the same knob
    # a user-defined intranet service uses).
    plugin = api("echo", allow_private=True)
    assert plugin.echo() == {"ok": True, "path": "/echo"}
    assert Handler.seen == ["/echo"]


def test_list_services_sees_local_catalog(catalog):
    assert "echo" in list_services()


def test_missing_service_raises_not_found(catalog, monkeypatch):
    monkeypatch.setenv(services.SERVICES_OFFLINE_ENV, "1")
    with pytest.raises(ApiNotFound, match="no local dir"):
        api("nope")


def test_offline_skips_cdn(catalog, monkeypatch):
    monkeypatch.setenv(services.SERVICES_OFFLINE_ENV, "1")
    monkeypatch.setenv(services.SERVICES_CDN_ENV, "http://127.0.0.1:1/cdn")
    services._MANIFEST_CACHE.clear()
    # Local dir still wins; the CDN rung is never reached.
    assert api("echo", allow_private=True).echo()["ok"] is True


def test_cdn_failure_raises_network(catalog, monkeypatch):
    # Empty local dir (only the CDN rung remains) → a dead CDN is ApiNetwork.
    monkeypatch.setenv(services.SERVICES_CDN_ENV, "http://127.0.0.1:1/cdn")
    monkeypatch.delenv(services.SERVICES_DIR_ENV, raising=False)
    services._PLUGIN_CACHE.clear()
    services._MANIFEST_CACHE.clear()
    with pytest.raises(ApiError):
        api("echo")


def test_private_host_blocked_for_catalog(catalog, monkeypatch):
    # A catalog entry pointing at a private IP is rejected unless allow_private.
    d = Path(os.environ[services.SERVICES_DIR_ENV])
    manifest = json.loads(json.dumps(MINIMAL_MANIFEST))
    manifest["servers"][0]["url"] = "http://192.168.1.10"
    (d / "intranet.json").write_text(json.dumps(manifest))
    services._PLUGIN_CACHE.clear()
    services._MANIFEST_CACHE.clear()
    with pytest.raises(ApiError, match="private"):
        api("intranet")
    # …and the explicit opt-in lets a user-defined intranet service through:
    # it resolves (the guard no longer blocks) and exposes its operations.
    plugin = api("intranet", allow_private=True)
    assert "echo" in plugin.operations  # the manifest's operationId


def test_probe_reports_ok(server, catalog):
    result = probe("echo", allow_private=True)
    assert result == {"ok": True, "service": "echo", "error": None}


def test_probe_reports_resolution_failure_without_raising(catalog, monkeypatch):
    monkeypatch.setenv(services.SERVICES_OFFLINE_ENV, "1")
    result = probe("missing")
    assert result["ok"] is False
    assert "missing" in result["error"] or "no local dir" in result["error"]


def test_preflight_covers_every_service(server, catalog):
    results = preflight(["echo", "missing"], allow_private=True)
    assert results["echo"]["ok"] is True
    assert results["missing"]["ok"] is False
