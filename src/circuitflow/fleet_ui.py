"""The Fleet Manager console shell.

The console is a client-rendered single page over the Fleet Manager JSON
API (``GET /api/fleet/snapshot`` plus the ``/api/fleet/*`` mutations).
The server ships three things and nothing else:

* the HTML shell below (``shell_html``),
* the static assets ``assets/fleet/app.css`` and ``assets/fleet/app.js``,
* a small server-rendered login form (``login_html``) — the only page
  that is not client-rendered, because it exists before any session does.

The shell carries no fleet data: every page renders from the snapshot the
client fetches, so the same document serves every route and deep links
work on first paint. Pass ``snapshot=`` to bake data into the boot object
(read-only preview mode used for docs screenshots and offline review).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

_ASSETS = Path(__file__).resolve().parent / "assets" / "fleet"
_CACHE: dict = {}


def _asset(name: str) -> str:
    if name not in _CACHE:
        _CACHE[name] = (_ASSETS / name).read_text(encoding="utf-8")
    return _CACHE[name]


def css() -> str:
    return _asset("app.css")


def js() -> str:
    return _asset("app.js")


def _esc(value: Any) -> str:
    return (str(value if value is not None else "")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#39;"))


def _safe_next(value: Optional[str]) -> str:
    """Only same-site absolute paths are acceptable post-login redirects."""
    text = str(value or "")
    if text.startswith("/") and not text.startswith("//"):
        return text
    return ""


def _boot_json(name: str, version: str, snapshot: Optional[dict]) -> str:
    boot: dict = {"name": name or "Fleet Manager", "version": version or ""}
    if snapshot is not None:
        boot["snapshot"] = snapshot
    # "</" would close the inline <script> early inside string values.
    return json.dumps(boot).replace("</", "<\\/")


def shell_html(*, name: str = "Fleet Manager", version: str = "",
               snapshot: Optional[dict] = None) -> str:
    """The console document. Same shell for every route; the client picks
    the view from ``location.pathname``."""
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Fleet Manager</title>"
        "<link rel='stylesheet' href='/assets/fleet/app.css'>"
        "</head><body>"
        "<div id='top'></div>"
        "<main class='wrap' id='app'><div class='skeleton'>Loading fleet…</div></main>"
        "<div id='drawer-root'></div>"
        "<div id='toasts'></div>"
        "<noscript><p style='padding:2rem'>The Fleet Manager console needs JavaScript. "
        "The JSON API remains available under /api/fleet/.</p></noscript>"
        "<script>window.__FLEET_BOOT__=" + _boot_json(name, version, snapshot) + ";</script>"
        "<script src='/assets/fleet/app.js'></script>"
        "</body></html>"
    )


def login_html(error: str = "", next_url: str = "") -> str:
    """The pre-session login form (the console itself renders client-side
    and redirects here when the API answers 401)."""
    next_url = _safe_next(next_url)
    err = "<p class='bad' role='alert'>%s</p>" % _esc(error) if error else ""
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Fleet Manager — log in</title>"
        "<link rel='stylesheet' href='/assets/fleet/app.css'>"
        "<style>body{display:flex;align-items:center;justify-content:center;min-height:100vh}"
        ".login{width:340px}</style>"
        "</head><body><div class='card login'>"
        "<h1 style='font-size:1.2rem;margin-top:0'>Fleet Manager</h1>"
        + err +
        "<form method='post' action='/login'>"
        "<input type='hidden' name='next' value='" + _esc(next_url) + "'>"
        "<div class='field'><span class='lbl'>Username</span>"
        "<input name='username' required autofocus></div>"
        "<div class='field'><span class='lbl'>Password</span>"
        "<input name='password' type='password' required></div>"
        "<button type='submit' style='margin-top:.4rem'>Log in</button>"
        "</form></div></body></html>"
    )