"""Circuitry cloud + your-cloud deployment for the CLI (docs/deploy.md).

Stdlib-only (the CLI's rule): HTTP via urllib, JSON everywhere, errors as
one named line. The control plane is Circuitry's own API — machines are
Cloud Circuits provisioned by `/api/cloud-eserver/*` under the caller's
personal access token (`circuitflow login`, device flow); file/command
delivery onto a running machine goes through `/api/cloud-eserver/run`,
which enforces ownership server-side.

External providers (aws/gcp/azure/kubernetes) are the generate-and-shell-out
shape: write the bundle + provider config files the user owns, then run the
provider's own CLI with the user's sign-in when it is present and `--dry-run`
was not passed. Circuitry never holds provider credentials.
"""

from __future__ import annotations

import json
import os
import platform
import socket
import re
import shlex
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_API_URL = "https://circuitry.dev"
# Undocumented local-dev override: point the CLI at a local Circuitry dev
# server instead of rebuilding staging. `circuitflow --local …` or
# CIRCUITFLOW_LOCAL=http://localhost:3017/some-worktree.
LOCAL_API_URL = "http://localhost:3001"
APP_ROOT = "app/circuitflow-apps"  # sandbox writeFiles root (see orchestrator WORKDIR)


class CliError(Exception):
    """A user-facing CLI failure: one plain sentence, exit 1."""


# --------------------------------------------------------------------------
# credentials + HTTP
# --------------------------------------------------------------------------

def creds_path() -> Path:
    override = os.environ.get("CIRCUITFLOW_CREDS")
    if override:
        return Path(override)
    return Path.home() / ".circuitflow" / "credentials.json"


def load_creds() -> Dict[str, Any]:
    path = creds_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_creds(creds: Dict[str, Any]) -> None:
    path = creds_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.write_text(json.dumps(creds, indent=2), encoding="utf-8")
    if os.name == "posix":
        # Repair, not just create: a pre-existing loose dir gets tightened too.
        for target, mode in ((path.parent, 0o700), (path, 0o600)):
            try:
                os.chmod(target, mode)
            except OSError:
                pass
    elif sys.platform == "win32":
        # NTFS has no mode bits; strip inherited ACEs so other local users
        # cannot read the token file. Best-effort: failure leaves defaults.
        try:
            subprocess.run(["icacls", str(path), "/inheritance:r",
                            "/grant:r", "%USERNAME%:F"],
                           capture_output=True, timeout=15)
        except Exception:
            pass


def clear_creds() -> None:
    path = creds_path()
    try:
        path.unlink()
    except OSError:
        pass


def api_base() -> str:
    env = os.environ.get("CIRCUITFLOW_API_URL")
    if env:
        return env.rstrip("/")
    local = os.environ.get("CIRCUITFLOW_LOCAL")
    if local:
        return (local if "://" in local else LOCAL_API_URL).rstrip("/")
    return str(load_creds().get("api_url") or DEFAULT_API_URL).rstrip("/")


def current_token() -> Optional[str]:
    env = os.environ.get("CIRCUITFLOW_TOKEN")
    if env:
        return env
    token = load_creds().get("token")
    return str(token) if token else None


def _request(method: str, path: str, body: Optional[dict] = None,
             token: Optional[str] = None, base: Optional[str] = None) -> dict:
    url = (base or api_base()) + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", "circuitflow-cli")
    auth = token if token is not None else current_token()
    if auth:
        req.add_header("Authorization", "Bearer " + auth)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        message = "HTTP %s" % exc.code
        try:
            parsed = json.loads(exc.read().decode("utf-8"))
            if isinstance(parsed, dict) and parsed.get("error"):
                message = str(parsed["error"])
        except Exception:
            pass
        raise CliError(message)
    except urllib.error.URLError as exc:
        raise CliError("Cannot reach %s (%s). Is the network up?" % (url, exc.reason))


def require_token() -> str:
    token = current_token()
    if not token:
        raise CliError("Not signed in. Run `circuitflow login` first.")
    return token


# --------------------------------------------------------------------------
# login / logout / whoami
# --------------------------------------------------------------------------

def _device_name() -> str:
    try:
        host = socket.gethostname() or "unknown"
    except Exception:
        host = "unknown"
    return "%s · %s" % (host, platform.system() or "unknown")


def login(no_browser: bool = False, timeout_sec: int = 600) -> dict:
    base = api_base()
    previous = current_token()
    start = _request("POST", "/api/cli/device", {"device_name": _device_name()}, token="", base=base)
    url = str(start.get("verification_url") or "")
    code = str(start.get("user_code") or "")
    interval = float(start.get("interval") or 2)
    if not url:
        raise CliError("Sign-in did not return a verification URL.")
    print("Open %s and approve code %s" % (url, code))
    if not no_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    deadline = time.time() + timeout_sec
    device_code = str(start.get("device_code") or "")
    while time.time() < deadline:
        time.sleep(interval)
        poll = _request("GET", "/api/cli/device?device_code=" + urllib.parse.quote(device_code),
                        token="", base=base)
        status = str(poll.get("status") or "")
        if status == "approved":
            token = str(poll.get("token") or "")
            if not token:
                raise CliError("Approval finished but no token came back. Run `circuitflow login` again.")
            # Never persist a localhost API URL: a local login must not make
            # later non-local commands keep talking to the dev server.
            stored_base = DEFAULT_API_URL if base.startswith(
                ("http://localhost", "http://127.0.0.1")) else base
            save_creds({"token": token, "api_url": stored_base})
            # Re-login replaces: revoke the token this machine held before, so
            # overwritten credentials do not stay valid forever. Best-effort —
            # the new sign-in already succeeded either way.
            replaced = False
            if previous and previous != token:
                try:
                    _request("DELETE", "/api/cli/whoami", token=previous, base=base)
                    replaced = True
                except CliError:
                    pass
            return {"status": "signed_in", "api_url": base, "replaced_previous": replaced,
                    "hint": "Token saved at ~/.circuitflow/credentials.json (mode 0600). "
                            "For CI/env use run `circuitflow token`, or mint one in "
                            "Circuitry Settings → CLI tokens."}
        if status in ("denied", "expired"):
            raise CliError("Sign-in %s before it was approved. Run `circuitflow login` again." % status)
    raise CliError("Sign-in timed out. Run `circuitflow login` again.")


def print_token() -> str:
    """The current token, for saving into a CI secret / env var.

    Deliberately a separate, explicit command: login itself never prints the
    token (terminal scrollback and CI logs are no place for it), but the
    env-var path needs a supported way to read it back.
    """
    token = current_token()
    if not token:
        raise CliError("Not signed in. Run `circuitflow login` first.")
    return token


def logout() -> dict:
    warnings: List[str] = []
    revoked: List[str] = []
    env_token = os.environ.get("CIRCUITFLOW_TOKEN") or None
    file_token = load_creds().get("token")
    candidates: List[Tuple[str, str]] = []
    if env_token:
        candidates.append(("environment token", str(env_token)))
    if file_token and str(file_token) != env_token:
        candidates.append(("stored token", str(file_token)))
    for label, token in candidates:
        try:
            _request("DELETE", "/api/cli/whoami", token=token)
            revoked.append(label)
        except CliError as exc:
            warnings.append(
                "Could not revoke the %s (%s) — it stays valid until it expires "
                "or you revoke it in Settings → CLI tokens." % (label, exc))
    if env_token:
        warnings.append(
            "CIRCUITFLOW_TOKEN is set in your environment: unset it for this "
            "shell to finish signing out (the stored token was cleared).")
    clear_creds()
    result: Dict[str, Any] = {"status": "signed_out", "revoked": revoked}
    if warnings:
        result["warnings"] = warnings
    return result


def whoami() -> dict:
    require_token()
    return _request("GET", "/api/cli/whoami")


# --------------------------------------------------------------------------
# machines (Circuitry cloud)
# --------------------------------------------------------------------------

def list_machines() -> List[dict]:
    require_token()
    body = _request("GET", "/api/cloud-eserver/list")
    servers = body.get("servers")
    return servers if isinstance(servers, list) else []


def resolve_machine(name: Optional[str]) -> dict:
    machines = list_machines()
    if not machines:
        raise CliError("No machines yet. Create one: `circuitflow machine create builds`.")
    if name is None:
        if len(machines) == 1:
            return machines[0]
        names = ", ".join(str(m.get("name") or m.get("instanceId")) for m in machines)
        raise CliError("Which machine? Pass --machine. Machines: %s" % names)
    for record in machines:
        if name in (record.get("name"), record.get("instanceId")):
            return record
    raise CliError("No machine named %r. Machines: %s" % (
        name, ", ".join(str(m.get("name") or m.get("instanceId")) for m in machines)))


def machine_create(name: str, cpus: int = 2, sleep_minutes: int = 30, disk_gb: int = 0) -> dict:
    require_token()
    body = {"name": name, "vcpus": cpus}
    if disk_gb:
        body["diskGb"] = disk_gb
    record = _request("POST", "/api/cloud-eserver/provision", body)
    if sleep_minutes != 30:
        _request("POST", "/api/cloud-eserver/sleep",
                 {"instanceId": record.get("instanceId"), "sleepMinutes": sleep_minutes})
        record = dict(record)
        record["sleepMinutes"] = sleep_minutes
    return record


def machine_wake(name: Optional[str]) -> dict:
    require_token()
    record = resolve_machine(name)
    return _request("POST", "/api/cloud-eserver/wake", {"instanceId": record.get("instanceId")})


def machine_act(action: str, name: Optional[str], cpus: Optional[int] = None,
                sleep_minutes: Optional[int] = None, disk_gb: Optional[int] = None) -> dict:
    require_token()
    record = resolve_machine(name)
    instance_id = record.get("instanceId")
    if action == "disk":
        if not disk_gb:
            raise CliError("Pass --size GB (the drive size to attach).")
        return _request("POST", "/api/cloud-eserver/disk",
                        {"instanceId": instance_id, "diskGb": disk_gb})
    if action == "resize":
        return _request("POST", "/api/cloud-eserver/resize",
                        {"instanceId": instance_id, "vcpus": cpus})
    if action == "sleep":
        return _request("POST", "/api/cloud-eserver/sleep",
                        {"instanceId": instance_id, "sleepMinutes": sleep_minutes or 30})
    if action == "wake":
        return _request("POST", "/api/cloud-eserver/wake", {"instanceId": instance_id})
    if action == "destroy":
        _request("POST", "/api/cloud-eserver/destroy", {"instanceId": instance_id})
        return {"instanceId": instance_id, "destroyed": True}
    raise CliError("Unknown machine action %r." % action)


def machine_shell(name: Optional[str]) -> dict:
    record = resolve_machine(name)
    if record.get("state") == "stopped" or not record.get("url"):
        record = machine_wake(str(record.get("name") or record.get("instanceId")))
    return {
        "machine": record.get("name"),
        "url": api_base() + "/editor",
        "note": "Open Circuitry and choose %s — its terminal is the shell." % record.get("name"),
    }


def usage(name: Optional[str] = None, all_machines: bool = False) -> dict:
    """Account usage (the Usage dialog's numbers) and/or per-machine spend.

    No name and no --all: the account view — balance, cycle, category
    breakdown — plus every machine's month totals. `usage NAME`: one machine.
    `--all`: every machine, account totals only.
    """
    require_token()
    machines_body = _request("GET", "/api/cloud-eserver/usage")
    servers: Dict[str, Any] = machines_body.get("servers") or {}
    month = machines_body.get("month")
    # Names for display, best-effort: usage must not fail over a name lookup.
    names: Dict[str, str] = {}
    try:
        for record in list_machines():
            if record.get("instanceId"):
                names[str(record["instanceId"])] = str(record.get("name") or record["instanceId"])
    except CliError:
        pass

    def machine_row(instance_id: str, spend: dict) -> dict:
        row = {"machine": names.get(instance_id, instance_id), "instanceId": instance_id}
        for key in ("timeUsd", "storageUsd", "dataUsd", "totalUsd", "runningMs", "retainedMonthlyUsd",
                    "vcpus", "diskGb", "costs"):
            if key in spend:
                row[key] = spend[key]
        return row

    totals = {"timeUsd": 0.0, "storageUsd": 0.0, "dataUsd": 0.0, "totalUsd": 0.0}
    for spend in servers.values():
        for key in totals:
            totals[key] += float(spend.get(key) or 0)
    totals = {k: round(v, 6) for k, v in totals.items()}

    if name:
        record = resolve_machine(name)
        instance_id = str(record.get("instanceId"))
        spend = servers.get(instance_id)
        if spend is None:
            raise CliError("No usage recorded for %r this month." % name)
        return {"month": month, "machine": machine_row(instance_id, spend)}

    rows = [machine_row(iid, spend) for iid, spend in sorted(servers.items())]
    if all_machines:
        return {"month": month, "totals": totals, "machines": rows}

    account = _request("GET", "/api/account/usage-summary")
    return {
        "month": month,
        "account": {
            "tier": account.get("tierName") or account.get("tier"),
            "includedUsd": account.get("includedUsd"),
            "toppedUpUsd": account.get("toppedUpUsd"),
            "spentUsd": account.get("spentUsd"),
            "balanceUsd": account.get("balanceUsd"),
            "periodEnd": account.get("periodEnd"),
            "storage": account.get("storage"),
        },
        "breakdown": account.get("breakdown") or {},
        "breakdownTotalUsd": account.get("breakdownTotalUsd"),
        "machines": {"totals": totals, "rows": rows},
    }


def open_machine(name: Optional[str]) -> dict:
    record = resolve_machine(name)
    if record.get("state") == "stopped" or not record.get("appUrl"):
        record = machine_wake(str(record.get("name") or record.get("instanceId")))
    url = record.get("appUrl")
    if not url:
        raise CliError("Machine %r is running but has no web URL yet." % record.get("name"))
    return {"machine": record.get("name"), "url": url, "state": record.get("state")}


# --------------------------------------------------------------------------
# run-on-machine + secrets
# --------------------------------------------------------------------------

def run_on_machine(instance_id: str, files: List[dict], commands: List[str]) -> dict:
    require_token()
    return _request("POST", "/api/cloud-eserver/run",
                    {"instanceId": instance_id, "files": files, "commands": commands})


def _machine_dir(stem: str) -> str:
    return "%s/%s" % (APP_ROOT, stem)


def _sandbox_cd(stem: str) -> str:
    return ("cd /vercel/sandbox/%s 2>/dev/null || cd %s" % (_machine_dir(stem), _machine_dir(stem)))


def secrets_set(machine: str, key: str, value: Optional[str] = None) -> dict:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key or ""):
        raise CliError("Invalid secret name %r." % key)
    if value is None:
        import getpass
        value = getpass.getpass("%s: " % key)
        if not value:
            raise CliError("No value given.")
    record = resolve_machine(machine)
    if record.get("state") == "stopped":
        record = machine_wake(machine)
    env_path = "~/.circuitflow/secrets.env"
    command = (
        "mkdir -p ~/.circuitflow && touch %s && "
        "(grep -v '^%s=' %s > %s.tmp || true) && "
        "printf '%%s=%%s\\n' %s %s >> %s.tmp && "
        "mv %s.tmp %s && chmod 600 %s"
        % (env_path, key, env_path, env_path, shlex.quote(key), shlex.quote(value),
           env_path, env_path, env_path, env_path)
    )
    result = run_on_machine(str(record.get("instanceId")), [], [command])
    _check_results(result)
    return {"machine": record.get("name"), "secret": key, "stored": True}


def secrets_list(machine: str) -> dict:
    record = resolve_machine(machine)
    if record.get("state") == "stopped":
        record = machine_wake(machine)
    result = run_on_machine(str(record.get("instanceId")), [],
                            ["cut -d= -f1 ~/.circuitflow/secrets.env 2>/dev/null || true"])
    _check_results(result)
    names = []
    for entry in result.get("results") or []:
        names = [ln.strip() for ln in str(entry.get("stdoutTail") or "").splitlines() if ln.strip()]
    return {"machine": record.get("name"), "secrets": names}


def _check_results(result: dict) -> None:
    for entry in result.get("results") or []:
        code = entry.get("exitCode")
        if code not in (0, None):
            tail = str(entry.get("stdoutTail") or "").strip()
            raise CliError("On-machine command failed (exit %s)%s" % (code, ": " + tail[-300:] if tail else ""))


# --------------------------------------------------------------------------
# bundles (shared with `circuitflow bundle`)
# --------------------------------------------------------------------------

# The port each dialect binds when run as `python app.py` on a machine.
DIALECT_PORTS = {"fastapi": 8000, "starlette": 8000, "stdlib": 8000, "flask": 5000}


def stem_of(path: str) -> str:
    stem = re.sub(r"[^0-9A-Za-z_]", "_", Path(path).stem) or "flow"
    return "flow_" + stem if stem[0].isdigit() else stem


def bundle_files(file: str, target: str, entry: Optional[str]) -> Dict[str, str]:
    """Bundle files for an API flow: {filename: content} (no IO)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("_circuitflow_bundle_src", file)
    if spec is None or spec.loader is None:
        raise CliError("load: cannot load %s" % file)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)  # type: ignore[union-attr]
    except Exception as exc:
        raise CliError("load: %s: %s" % (type(exc).__name__, exc))
    entry_name = entry or _flow_entry(module)
    if entry_name is None:
        raise CliError("no @flow function (or main) in %s" % file)
    stem = stem_of(file)
    from .__main__ import _BUNDLE_TEMPLATES as _templates  # one source of truth (bundle)
    template, requirements, _readme = _templates[target]
    entrypoint = "handler.py" if target == "lambda" else "app.py"
    return {
        stem + ".py": Path(file).read_text(encoding="utf-8"),
        entrypoint: template.format(stem=stem, entry=entry_name),
        "requirements.txt": requirements,
    }


def _flow_entry(module: Any) -> Optional[str]:
    # Mirrors __main__._flow_entry: the @flow-marked function (first defined),
    # else `main`.
    for name, value in vars(module).items():
        if name.startswith("_"):
            continue
        if callable(value) and getattr(value, "__circuitflow_flow__", None):
            return name
    return "main" if callable(getattr(module, "main", None)) else None


def write_files(out: Path, files: Dict[str, str], force: bool = False) -> List[str]:
    if out.exists() and any(out.iterdir()) and not force:
        raise CliError("%s already exists and is not empty (pass --force)" % out)
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for name, content in files.items():
        dest = out / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")
        written.append(str(dest))
    return written


# --------------------------------------------------------------------------
# deploy onto a Circuitry cloud machine
# --------------------------------------------------------------------------

PROXY_SCRIPT = '''import http.client, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TARGET = int(sys.argv[1]) if len(sys.argv) > 1 else 8000

class Proxy(BaseHTTPRequestHandler):
    def _forward(self, method):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)) if method in ("POST", "PUT", "PATCH") else None
        conn = http.client.HTTPConnection("127.0.0.1", TARGET, timeout=120)
        headers = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "content-length")}
        try:
            conn.request(method, self.path, body=body, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            self.send_response(resp.status)
            for k, v in resp.getheaders():
                if k.lower() != "transfer-encoding":
                    self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except OSError:
            self.send_response(502); self.send_header("Content-Type", "text/plain"); self.end_headers()
            self.wfile.write(b"circuitflow: upstream is not answering yet")
        finally:
            conn.close()
    def do_GET(self): self._forward("GET")
    def do_POST(self): self._forward("POST")
    def do_PUT(self): self._forward("PUT")
    def do_DELETE(self): self._forward("DELETE")
    def do_PATCH(self): self._forward("PATCH")
    def log_message(self, *a): pass

ThreadingHTTPServer(("0.0.0.0", 3000), Proxy).serve_forever()
'''

RUNNER_FACTORY = '''import runpy, sys
sys.path.insert(0, ".")
ns = runpy.run_path("{stem}.py", run_name="__main__")
for value in ns.values():
    serve = getattr(value, "serve", None)
    if callable(serve) and type(value).__name__ == "Factory":
        serve()
        break
'''

RUNNER_FLEET = '''import runpy, sys
sys.path.insert(0, ".")
ns = runpy.run_path("{stem}.py", run_name="__main__")
for value in ns.values():
    serve_ui = getattr(value, "serve_ui", None)
    if callable(serve_ui) and type(value).__name__ == "FleetManager":
        serve_ui(host="127.0.0.1", port=8100, block=True)
        break
'''


def _launch_command(kind: str, stem: str, target: str) -> Tuple[str, int, str]:
    """(start command inside the app dir, upstream port, log filename)."""
    secrets = "set -a; [ -f ~/.circuitflow/secrets.env ] && . ~/.circuitflow/secrets.env; set +a; "
    if kind == "api":
        port = DIALECT_PORTS.get(target, 8000)
        return ("nohup .venv/bin/python app.py > app.log 2>&1 & echo $! > app.pid", port, "app.log")
    if kind == "factory":
        return (secrets + "nohup .venv/bin/python runner.py > factory.log 2>&1 & echo $! > factory.pid", 8000, "factory.log")
    return (secrets + "nohup .venv/bin/python runner.py > fleet.log 2>&1 & echo $! > fleet.pid", 8100, "fleet.log")


def deploy_to_machine(kind: str, file: str, machine: Optional[str],
                      target: str = "fastapi", entry: Optional[str] = None) -> dict:
    require_token()
    stem = stem_of(file)
    record = resolve_machine(machine)
    if record.get("state") == "stopped" or not record.get("appUrl"):
        record = machine_wake(str(record.get("name") or record.get("instanceId")))
    instance_id = str(record.get("instanceId"))
    source = Path(file).read_text(encoding="utf-8")
    files_map: Dict[str, str] = {stem + ".py": source}
    if kind == "api":
        if target in ("lambda", "django"):
            raise CliError(
                "The %s target cannot run as a long-lived app on a Circuitry cloud machine. "
                "Use --target fastapi/flask/starlette/stdlib, or --provider aws for lambda." % target)
        bundle = bundle_files(file, target, entry)
        files_map.update(bundle)
        requirements = "circuitflow[serve,flask,starlette]\nuvicorn\n"
        files_map["requirements.txt"] = requirements
    elif kind == "factory":
        files_map["runner.py"] = RUNNER_FACTORY.format(stem=stem)
        files_map["requirements.txt"] = "circuitflow[postgres]\n"
    elif kind == "fleet":
        files_map["runner.py"] = RUNNER_FLEET.format(stem=stem)
        files_map["requirements.txt"] = "circuitflow[postgres]\n"
    else:
        raise CliError("Unknown deploy kind %r." % kind)
    files_map["proxy.py"] = PROXY_SCRIPT
    start_cmd, upstream_port, log_name = _launch_command(kind, stem, target)
    commands = [
        "mkdir -p /vercel/sandbox/%s ~/circuitflow-apps/%s" % (_machine_dir(stem), stem),
        "%s && python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt" % _sandbox_cd(stem),
        "%s && (pkill -f 'circuitflow-apps/%s' || true) && sleep 1" % (_sandbox_cd(stem), stem),
        "%s && %s" % (_sandbox_cd(stem), start_cmd),
        "%s && (pkill -f 'proxy.py %s' || true); nohup python3 proxy.py %d > proxy.log 2>&1 & echo proxied"
        % (_sandbox_cd(stem), upstream_port, upstream_port),
        "sleep 2; %s && tail -20 %s" % (_sandbox_cd(stem), log_name),
    ]
    files = [{"path": "%s/%s" % (_machine_dir(stem), name), "content": content}
             for name, content in files_map.items()]
    result = run_on_machine(instance_id, files, commands)
    _check_results(result)
    tail = ""
    results = result.get("results") or []
    if results:
        tail = str(results[-1].get("stdoutTail") or "").strip()
    return {
        "kind": kind,
        "machine": record.get("name"),
        "instanceId": instance_id,
        "url": record.get("appUrl"),
        "upstreamPort": upstream_port,
        "logTail": tail[-2000:],
    }


def undeploy_from_machine(kind: str, name: str, machine: Optional[str]) -> dict:
    record = resolve_machine(machine)
    if record.get("state") == "stopped":
        record = machine_wake(str(record.get("name") or record.get("instanceId")))
    stem = stem_of(name)
    run_on_machine(str(record.get("instanceId")), [], [
        "(pkill -f 'circuitflow-apps/%s' || true); rm -rf /vercel/sandbox/%s ~/%s; echo removed"
        % (stem, _machine_dir(stem), "circuitflow-apps/" + stem),
    ])
    return {"kind": kind, "name": stem, "machine": record.get("name"), "removed": True}


def machine_logs(name: str, machine: Optional[str]) -> dict:
    record = resolve_machine(machine)
    if record.get("state") == "stopped":
        record = machine_wake(str(record.get("name") or record.get("instanceId")))
    stem = stem_of(name)
    result = run_on_machine(str(record.get("instanceId")), [], [
        "tail -100 /vercel/sandbox/%s/*.log 2>/dev/null || tail -100 ~/%s/*.log 2>/dev/null || echo 'no logs yet'"
        % (_machine_dir(stem), "circuitflow-apps/" + stem),
    ])
    _check_results(result)
    tail = ""
    results = result.get("results") or []
    if results:
        tail = str(results[-1].get("stdoutTail") or "")
    return {"name": stem, "machine": record.get("name"), "logs": tail[-6000:]}


# --------------------------------------------------------------------------
# your-cloud providers (aws / gcp / azure / kubernetes)
#
# The shape, learned the hard way: a provider is never "just deploy". Every
# one needs (1) its CLI installed, (2) a sign-in, (3) an account/project
# picked, (4) a target service picked (or created), and (5) a cleanup path
# that does notleave money running. provider_deploy does those in order:
# discover READ-ONLY first (account, project, region), resolve the target
# from flags > provider config > named error, write the bundle + provider
# config files, and only then run the provider CLI — with the user's own
# sign-in, never ours. The result JSON always carries the resolved
# account/target and the exact cleanup command.
# --------------------------------------------------------------------------

DOCKERFILE_API = """FROM python:3.12-slim
WORKDIR /app
COPY . /app
RUN pip install --no-cache-dir -r requirements.txt
EXPOSE {port}
CMD {cmd}
"""

DOCKERFILE_FACTORY = """FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git \
 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir "psycopg[binary]"  # circuitflow itself is vendored in the bundle (not on PyPI yet)
WORKDIR /app
COPY . /app
CMD ["python", "{stem}.py"]
"""


def _api_port(target: str) -> int:
    return DIALECT_PORTS.get(target, 8000)


def _kind_port(kind: str, target: str) -> int:
    if kind == "api":
        return _api_port(target)
    return 8000 if kind == "factory" else 8100


def _api_cmd(target: str) -> str:
    if target in ("flask", "stdlib"):
        return '["python", "app.py"]'
    return '["python", "-m", "uvicorn", "app:app", "--host", "0.0.0.0", "--port", "%d"]' % _api_port(target)


def _capture(argv: List[str], timeout: int = 60) -> str:
    """Run a read-only discovery command; stdout stripped, or "" on any failure."""
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return (proc.stdout or "").strip() if proc.returncode == 0 else ""
    except Exception:
        return ""


def _run_provider_cli(cmd: List[str], cwd: Optional[str] = None) -> Tuple[int, str]:
    env = dict(os.environ)
    if cmd and cmd[0] == "sam":
        env["SAM_CLI_TELEMETRY_OPTOUT"] = "1"  # first-run prompt blocks unattended deploys
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800, env=env, cwd=cwd)
    except OSError as exc:
        return 127, str(exc)
    out = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode, out.strip()[-2000:]


def _discover_gcp(project: Optional[str], region: Optional[str]) -> Dict[str, Any]:
    cli = shutil.which("gcloud")
    account = _capture([cli, "auth", "list", "--filter=status:ACTIVE", "--format=value(account)"]) if cli else ""
    if not project and cli:
        project = _capture([cli, "config", "get-value", "project"])
    if not region and cli:
        region = (_capture([cli, "config", "get-value", "run/region"])
                  or _capture([cli, "config", "get-value", "compute/region"]))
    return {"cli": cli, "account": account, "project": project or "",
            "region": region or "us-central1"}


def _discover_azure(subscription: Optional[str], location: Optional[str]) -> Dict[str, Any]:
    cli = shutil.which("az")
    account = ""
    if cli and not subscription:
        raw = _capture([cli, "account", "show", "--output", "json"])
        try:
            parsed = json.loads(raw) if raw else {}
            subscription = parsed.get("id") or ""
            account = parsed.get("name") or ""
        except Exception:
            pass
    elif cli and subscription:
        raw = _capture([cli, "account", "show", "--subscription", subscription, "--output", "json"])
        try:
            account = (json.loads(raw) if raw else {}).get("name") or ""
        except Exception:
            pass
    return {"cli": cli, "account": account, "subscription": subscription or "",
            "location": location or "eastus"}


def _discover_aws(region: Optional[str]) -> Dict[str, Any]:
    cli = shutil.which("aws")
    account = ""
    identity = ""
    if cli:
        raw = _capture([cli, "sts", "get-caller-identity", "--output", "json"])
        try:
            parsed = json.loads(raw) if raw else {}
            account = parsed.get("Account") or ""
            identity = parsed.get("Arn") or ""
        except Exception:
            pass
        if not region:
            region = _capture([cli, "configure", "get", "region"])
    region = region or os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-east-1"
    return {"cli": cli, "account": account, "identity": identity, "region": region}


def _k8s_yaml(name: str, image: str, port: int, factory: bool = False) -> str:
    stem = name
    pvc = ""
    volumes = ""
    mounts = ""
    if factory:
        pvc = (
            "---\napiVersion: v1\nkind: PersistentVolumeClaim\n"
            "metadata:\n  name: %s-state\nspec:\n  accessModes: [ReadWriteOnce]\n"
            "  resources:\n    requests:\n      storage: 2Gi\n" % stem
        )
        volumes = "\n        - name: state\n          persistentVolumeClaim:\n            claimName: %s-state" % stem
        mounts = "\n        - name: state\n          mountPath: /app/.circuitflow"
    return (
        "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: %s\nspec:\n"
        "  replicas: 1\n  selector:\n    matchLabels: {app: %s}\n"
        "  template:\n    metadata:\n      labels: {app: %s}\n    spec:\n      containers:\n"
        "        - name: %s\n          image: %s\n"
        "          ports: [{containerPort: %d}]%s%s\n"
        "          readinessProbe:\n            httpGet: {path: /healthz, port: %d}\n"
        % (stem, stem, stem, stem, image, port, mounts, volumes, port)
        + pvc
        + "---\napiVersion: v1\nkind: Service\nmetadata:\n  name: %s\nspec:\n"
          "  selector: {app: %s}\n  ports: [{port: %d}]\n" % (stem, stem, port)
    )


AWS_LAMBDA_DEPLOY_SH = """#!/usr/bin/env bash
# Generated by circuitflow deploy. Packages handler.py + the circuitflow
# wheel into a Lambda zip, ensures the execution role, and puts an HTTP
# API in front. Re-running updates the function code in place.
set -euo pipefail
REGION="{region}"
FUNC="{service}"
ROLE_NAME="circuitflow-lambda-exec"
cd "$(dirname "$0")"
rm -rf pkg bundle.zip
mkdir pkg
cp -r circuitflow pkg/
cp handler.py ./*.py pkg/ 2>/dev/null || true
(cd pkg && zip -qr ../bundle.zip .)
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
ROLE_ARN=$(aws iam get-role --role-name "$ROLE_NAME" --query Role.Arn --output text 2>/dev/null || true)
if [ -z "$ROLE_ARN" ]; then
  aws iam create-role --role-name "$ROLE_NAME" --assume-role-policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"lambda.amazonaws.com"},"Action":"sts:AssumeRole"}]}' >/dev/null
  aws iam attach-role-policy --role-name "$ROLE_NAME" --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole >/dev/null
  sleep 10
  ROLE_ARN=$(aws iam get-role --role-name "$ROLE_NAME" --query Role.Arn --output text)
fi
if aws lambda get-function --function-name "$FUNC" --region "$REGION" >/dev/null 2>&1; then
  aws lambda update-function-code --function-name "$FUNC" --zip-file fileb://bundle.zip --region "$REGION" >/dev/null
  echo "updated function $FUNC"
else
  aws lambda create-function --function-name "$FUNC" --runtime python3.12 --role "$ROLE_ARN" \
    --handler handler.handler --zip-file fileb://bundle.zip --region "$REGION" >/dev/null
  echo "created function $FUNC"
fi
API_ID=$(aws apigatewayv2 get-apis --region "$REGION" --query "Items[?Name=='$FUNC'].ApiId" --output text)
FUNC_ARN="arn:aws:lambda:$REGION:$ACCOUNT_ID:function:$FUNC"
if [ -z "$API_ID" ]; then
  # --target at creation is load-bearing: it auto-creates the $default stage
  # and catch-all route. Hand-assembling integration+route+stage afterwards
  # tested as 404s on every path in this account/region — do not "simplify".
  API_ID=$(aws apigatewayv2 create-api --name "$FUNC" --protocol-type HTTP \
    --target "$FUNC_ARN" --region "$REGION" --query ApiId --output text)
else
  INT=$(aws apigatewayv2 get-integrations --api-id "$API_ID" --region "$REGION" \
    --query "Items[0].IntegrationId" --output text)
  if [ -z "$INT" ]; then
    INT=$(aws apigatewayv2 create-integration --api-id "$API_ID" --integration-type AWS_PROXY \
      --integration-uri "$FUNC_ARN" --payload-format-version 2.0 \
      --region "$REGION" --query IntegrationId --output text)
    aws apigatewayv2 create-route --api-id "$API_ID" --route-key 'ANY /{proxy+}' \
      --target "integrations/$INT" --region "$REGION" >/dev/null
  fi
fi
# A CLI-created HTTP API has no $default stage until one is made — without
# it routes exist but nothing is deployed (every call 404s).
aws apigatewayv2 get-stage --api-id "$API_ID" --stage-name '$default' --region "$REGION" >/dev/null 2>&1 \
  || aws apigatewayv2 create-stage --api-id "$API_ID" --stage-name '$default' --region "$REGION" >/dev/null
# API Gateway needs explicit permission to invoke the function.
aws lambda add-permission --function-name "$FUNC" --region "$REGION" \
  --statement-id "apigw-$API_ID" --action lambda:InvokeFunction \
  --principal apigateway.amazonaws.com \
  --source-arn "arn:aws:execute-api:$REGION:$ACCOUNT_ID:$API_ID/*/*" >/dev/null 2>&1 || true
printf 'API_ID=%s\nFUNC=%s\nREGION=%s\n' "$API_ID" "$FUNC" "$REGION" > .deploy-info
echo "API: https://$API_ID.execute-api.$REGION.amazonaws.com"
"""

AWS_LAMBDA_CLEANUP_SH = """#!/usr/bin/env bash
# Generated by circuitflow deploy. Deletes the HTTP API and the Lambda
# function from deploy.sh. The shared execution role is left in place.
set -uo pipefail
cd "$(dirname "$0")"
[ -f .deploy-info ] && . ./.deploy-info
FUNC="${FUNC:-{service}}"; REGION="${REGION:-{region}}"; API_ID="${API_ID:-}"
if [ -n "$API_ID" ]; then
  aws apigatewayv2 delete-api --api-id "$API_ID" --region "$REGION" >/dev/null 2>&1 || true
fi
aws lambda delete-function --function-name "$FUNC" --region "$REGION" >/dev/null 2>&1 || true
echo "deleted $FUNC${API_ID:+ and api $API_ID}"
"""


def service_name_of(stem: str, override: Optional[str] = None) -> str:
    """Provider-safe service name: lowercase alnum + dashes, ≤63 chars.

    Stems are Python identifiers (underscores) for imports; Cloud Run,
    Container Apps and Kubernetes names forbid them, so the deployed
    service gets the dashed form. An explicit --name wins verbatim.
    """
    if override:
        return override
    dashed = re.sub(r"[^0-9a-z]+", "-", stem.lower()).strip("-")
    return (dashed or "circuitflow")[:59].rstrip("-") or "circuitflow"


def _vendored_package_files() -> Dict[str, str]:
    """The circuitflow package source, vendored into external bundles.

    The package is not on PyPI yet (`pip install circuitflow` fails), so a
    bundle that pip-installs it builds nowhere. Pure-Python source in the
    bundle root makes the artifact self-contained on every provider;
    binary assets (logos) are skipped — nothing imports them at runtime.
    """
    root = Path(__file__).resolve().parent
    out: Dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        rel = "circuitflow/" + path.relative_to(root).as_posix()
        try:
            out[rel] = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
    return out


# Dialect extras WITHOUT circuitflow itself (vendored above): what a bare
# pip install -r requirements.txt needs on the target machine/container.
EXT_REQUIREMENTS = {
    "fastapi": "fastapi\nuvicorn\n",
    "flask": "flask\ngunicorn\n",
    "starlette": "starlette\nuvicorn\n",
    "django": "django\n",
    "lambda": "",
    "stdlib": "",
}


def provider_deploy(kind: str, file: str, provider: str, target: str = "fastapi",
                    entry: Optional[str] = None, region: Optional[str] = None,
                    name: Optional[str] = None, namespace: Optional[str] = None,
                    out: Optional[str] = None, dry_run: bool = False,
                    force: bool = False, offline: bool = False,
                    enterprise: bool = False,
                    project: Optional[str] = None, subscription: Optional[str] = None,
                    resource_group: Optional[str] = None, environment: Optional[str] = None,
                    image: Optional[str] = None, min_instances: int = 0,
                    job: bool = False, context: Optional[str] = None,
                    execution_role: Optional[str] = None,
                    task_role: Optional[str] = None,
                    infrastructure_role: Optional[str] = None,
                    network: str = "public") -> dict:
    stem = stem_of(file)
    display = service_name_of(stem, name)
    port = _kind_port(kind, target)
    mode = "job" if job else "service"
    warnings: List[str] = []
    account = ""
    resolved: Dict[str, Any] = {}
    commands: List[str] = []
    cleanup = ""
    extra: Dict[str, str] = {}
    image = image or ("circuitflow/%s:latest" % stem)

    if kind == "api":
        files = bundle_files(file, target, entry)
        files["requirements.txt"] = EXT_REQUIREMENTS.get(target, "")
    else:
        files = {stem + ".py": Path(file).read_text(encoding="utf-8"),
                 "requirements.txt": "psycopg[binary]\n"}
    files.update(_vendored_package_files())

    if provider == "gcp":
        cfg = _discover_gcp(project, region)
        account, resolved = cfg["account"], {"project": cfg["project"], "region": cfg["region"], "service": display}
        if not cfg["cli"]:
            warnings.append("gcloud is not installed (https://cloud.google.com/sdk/docs/install).")
        elif not account:
            warnings.append("gcloud is not signed in. Run `gcloud auth login` first.")
        if not cfg["project"]:
            warnings.append("No GCP project chosen. Pass --project PROJECT_ID (see `gcloud projects list`).")
        proj_flag = " --project %s" % cfg["project"] if cfg["project"] else ""
        if job:
            commands = [
                "gcloud run jobs deploy %s --source .%s --region %s --wait" % (display, proj_flag, cfg["region"]),
                "gcloud run jobs execute %s --region %s%s --wait" % (display, cfg["region"], proj_flag),
            ]
            cleanup = "gcloud run jobs delete %s --region %s%s --quiet" % (display, cfg["region"], proj_flag)
        else:
            # Ingress is explicit: the project/org default may be internal-only,
            # which serves 403s to public callers (verified live on cognaris).
            ingress = "internal-and-cloud-load-balancing" if network == "private" else "all"
            unauth = " --allow-unauthenticated" if network != "private" else ""
            commands = ["gcloud run deploy %s --source .%s --region %s --port %d --min-instances %d --ingress %s%s --quiet"
                        % (display, proj_flag, cfg["region"], port, min_instances, ingress, unauth)]
            cleanup = "gcloud run services delete %s --region %s%s --quiet" % (display, cfg["region"], proj_flag)
            if kind != "api" and min_instances == 0:
                warnings.append("A factory/fleet SERVICE with --min-instances 0 sleeps between requests. "
                                "For run-once work use --job; for always-on use --min-instances 1 (billed around the clock).")
        dockerfile = (DOCKERFILE_API.format(port=port, cmd=_api_cmd(target)) if kind == "api"
                      else DOCKERFILE_FACTORY.format(stem=stem))
        extra = {"Dockerfile": dockerfile}
    elif provider == "azure":
        cfg = _discover_azure(subscription, region)
        account = cfg["account"]
        rg = resource_group or ("%s-rg" % display)
        env_name = environment or ("%s-env" % display)
        resolved = {"subscription": cfg["subscription"], "resourceGroup": rg,
                    "location": cfg["location"], "environment": env_name, "service": display}
        if job:
            raise CliError("Azure jobs need a registry image (--image with a pushed ACR/ECR/GAR image); "
                           "job-from-source is not generated yet. Use --provider gcp --job, or deploy a service.")
        if not cfg["cli"]:
            warnings.append("Azure CLI is not installed (https://learn.microsoft.com/cli/azure/).")
        elif not cfg["subscription"]:
            warnings.append("Azure CLI is not signed in. Run `az login` first.")
        sub_flag = " --subscription %s" % cfg["subscription"] if cfg["subscription"] else ""
        commands = [
            # containerapp up --source builds via a throwaway ACR it creates;
            # on a fresh subscription that namespace is unregistered and the
            # deploy dies with MissingSubscriptionRegistration (verified live).
            "az provider register --namespace Microsoft.ContainerRegistry --wait%s" % sub_flag,
            "az group create --name %s --location %s%s" % (rg, cfg["location"], sub_flag),
            "az containerapp env create --name %s --resource-group %s --location %s%s"
            % (env_name, rg, cfg["location"], sub_flag),
            "az containerapp up --name %s --resource-group %s --environment %s --source . "
            "--ingress %s --target-port %d%s%s"
            % (display, rg, env_name,
               "internal" if network == "private" else "external", port,
               (" --min-replicas %d" % min_instances) if min_instances else "", sub_flag),
        ]
        cleanup = ("az containerapp delete --name %s --resource-group %s --yes%s && "
                   "az group delete --name %s --yes%s (only if this deploy created the group)"
                   % (display, rg, sub_flag, rg, sub_flag))
        if kind != "api" and min_instances == 0:
            warnings.append("An always-sleeping factory service may scale to zero between requests; "
                            "pass --min-instances 1 for always-on (billed around the clock).")
        dockerfile = (DOCKERFILE_API.format(port=port, cmd=_api_cmd(target)) if kind == "api"
                      else DOCKERFILE_FACTORY.format(stem=stem))
        extra = {"Dockerfile": dockerfile}
    elif provider == "aws":
        cfg = _discover_aws(region)
        account, resolved = cfg["account"], {"region": cfg["region"], "service": display, "identity": cfg["identity"]}
        if not cfg["cli"]:
            warnings.append("AWS CLI is not installed (https://aws.amazon.com/cli/).")
        elif not account:
            warnings.append("AWS CLI is not signed in. Run `aws sso login` or `aws configure` first.")
        if kind == "api" and target == "lambda":
            # Zip deploy, no SAM/Docker/exact-python needed: the circuitflow
            # wheel is pure-Python, so pip-download + unzip + zip is the whole
            # build. deploy.sh is the generated, inspectable artifact.
            extra = {
                "deploy.sh": AWS_LAMBDA_DEPLOY_SH.replace("{service}", display).replace("{region}", cfg["region"]),
                "cleanup.sh": AWS_LAMBDA_CLEANUP_SH.replace("{service}", display).replace("{region}", cfg["region"]),
            }
            commands = ["bash deploy.sh"]
            cleanup = "bash cleanup.sh"
        else:
            if not execution_role or not task_role or not infrastructure_role:
                warnings.append("ECS Express Mode needs --execution-role, --task-role and "
                                "--infrastructure-role ARNs (IAM roles your account provides); "
                                "without them the commands below are a template to fill in, "
                                "not runnable as-is.")
            commands = ["aws ecs create-express-gateway-service --service-name %s --region %s "
                        "--primary-container {\"image\": \"%s\", \"containerPort\": %d}"
                        % (display, cfg["region"], image, port)]
            if execution_role:
                commands[0] += " --execution-role-arn %s" % execution_role
            if task_role:
                commands[0] += " --task-role-arn %s" % task_role
            if infrastructure_role:
                commands[0] += " --infrastructure-role-arn %s" % infrastructure_role
            cleanup = "aws ecs delete-express-gateway-service --service-arn <arn-from-create> --region %s" % cfg["region"]
            dockerfile = (DOCKERFILE_API.format(port=port, cmd=_api_cmd(target)) if kind == "api"
                          else DOCKERFILE_FACTORY.format(stem=stem))
            extra = {"Dockerfile": dockerfile}
    elif provider == "kubernetes":
        ns = namespace or "default"
        resolved = {"namespace": ns, "service": display, "image": image, "context": context or ""}
        extra = {"k8s.yaml": _k8s_yaml(stem, image, port, factory=(kind != "api"))}
        ctx_flag = " --context %s" % context if context else ""
        commands = [
            "docker build -t %s ." % image,
            "docker push %s" % image,
            "kubectl apply -n %s -f k8s.yaml%s" % (ns, ctx_flag),
        ]
        cleanup = "kubectl delete -n %s -f k8s.yaml%s" % (ns, ctx_flag)
        if "/" not in image.split(":")[0] or image.startswith("circuitflow/"):
            warnings.append("Image %s is a placeholder name — push it to a registry you control "
                            "(ECR/GAR/ACR/Harbor) and re-run with --image <registry>/<name>:<tag>." % image)
        if not _capture(["kubectl", "config", "current-context"] if not context else [shutil.which("kubectl") or "kubectl", "config", "current-context"]):
            warnings.append("No kubectl context selected. Run `kubectl config use-context <cluster>` "
                            "or pass --context.")
    else:
        raise CliError("Unknown provider %r (circuitry, aws, gcp, azure, kubernetes)." % provider)

    readme = "# %s — deployed to %s\n\nAccount: %s\nTarget: %s\n\nCommands:\n\n```bash\n%s\n```\n\nCleanup:\n\n```bash\n%s\n```\n%s" % (
        stem, provider, account or "(not signed in)", json.dumps(resolved), "\n".join(commands), cleanup,
        ("\nWarnings:\n" + "\n".join("- " + w for w in warnings) + "\n") if warnings else "")
    files.update(extra)
    files["README.md"] = readme
    out_dir = Path(out or "./bundle")
    written = write_files(out_dir, files, force=force)
    result: Dict[str, Any] = {
        "kind": kind, "provider": provider, "mode": mode, "name": display, "port": port,
        "account": account, "target": resolved, "image": image,
        "bundle": str(out_dir), "files": [Path(w).name for w in written],
        "commands": commands, "cleanup": cleanup,
    }
    if warnings:
        result["warnings"] = warnings
    if offline:
        result["offline"] = True
        if not dry_run and shutil.which("docker"):
            code, tail = _run_provider_cli(["docker", "build", "-t", image, str(out_dir)])
            if code == 0:
                code, tail = _run_provider_cli(["docker", "save", "-o", str(out_dir / (stem + ".tar")), image])
            result["status"] = "prepared" if code == 0 else "error"
            result["output"] = tail
            if code != 0:
                raise CliError("Offline image bundle failed: %s" % tail[-300:])
        else:
            result["status"] = "dry-run" if dry_run else "prepared"
            result["output"] = "Build and save the image with: docker build -t %s %s && docker save -o %s.tar %s" % (
                image, out_dir, stem, image)
        return result
    if dry_run:
        result["status"] = "dry-run"
        return result
    # Execute only with the provider CLI present AND signed in (discovery found
    # an account where the provider reports one); otherwise the written files
    # + commands are the deliverable, with the missing step named.
    signed_in = bool(account) if provider in ("gcp", "azure", "aws") else True
    cli_path = {"gcp": shutil.which("gcloud"), "azure": shutil.which("az"),
                "aws": shutil.which("aws"),
                "kubernetes": shutil.which("kubectl")}.get(provider)
    blockers = [w for w in warnings if "not installed" in w or "not signed in" in w or "No kubectl context" in w]
    if cli_path and signed_in and not blockers:
        if provider == "kubernetes":
            argv = ["kubectl", "apply", "-n", namespace or "default", "-f", str(out_dir / "k8s.yaml")]
            if context:
                argv.append("--context"); argv.append(context)
            code, tail = _run_provider_cli(argv)
        elif provider == "aws" and kind == "api" and target == "lambda":
            code, tail = _run_provider_cli(["bash", "deploy.sh"], cwd=str(out_dir))
        else:
            # --source . means the BUNDLE dir: provider CLIs must run there,
            # not wherever the user invoked circuitflow from.
            code, tail = 0, ""
            for cmd in commands:
                code, tail = _run_provider_cli(shlex.split(cmd), cwd=str(out_dir))
                if code != 0:
                    break
        result["status"] = "deployed" if code == 0 else "error"
        result["output"] = tail
        clean_tail = re.sub(r"\x1b\[[0-9;]*m", "", tail or "")
        url_match = re.search(r"https://[^^\s\"']+", clean_tail)
        if url_match and code == 0:
            result["url"] = url_match.group(0)
        if code != 0:
            raise CliError("Deploy command failed: %s" % tail[-900:])
    else:
        result["status"] = "prepared"
        result["output"] = ("Files written to %s. Deploy with:\n%s\nCleanup (when done):\n%s"
                            % (out_dir, "\n".join(commands), cleanup))
    return result
