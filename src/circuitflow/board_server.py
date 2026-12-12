"""The board, served by the plant itself (stdlib HTTP, no dependencies).

When a factory runs outside Circuitry there is no host board — so `serve()`
serves one: a direct port of the Circuitry factory board, server-rendered by
this process over the same board data. This increment is the core board:
lanes as columns, ticket cards and detail trails, claim from the page, and
the gate queue's approve/reject dispositions (which drain held passes,
because a hold only watches board state). Config panel, station monitor,
run log and integration settings are parity slices on top of this surface.

If a password is set the whole board sits behind a login (one shared
password, a session cookie); the caller decides whether that is wanted.
"""

from __future__ import annotations

import html
import hmac
import json
import secrets
import threading
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, quote, unquote, urlparse

_COLUMNS = (("queued", "Queued"), ("in-flight", "In flight"),
            ("review", "Review — at the gate"), ("done", "Done"), ("triage", "Triage"))

_CSS = """
body{font-family:system-ui,sans-serif;margin:2rem;color:#1c1c1e;background:#fafafa}
h1{font-size:1.3rem} h2{font-size:1.05rem;margin-top:0}
.cols{display:flex;gap:1rem;align-items:flex-start;flex-wrap:wrap}
.col{background:#fff;border:1px solid #ddd;border-radius:8px;padding:1rem;min-width:230px;flex:1}
.card{border:1px solid #e3e3e3;border-radius:6px;padding:.6rem;margin-bottom:.6rem}
.meta{color:#666;font-size:.8rem} a{color:#1456c8;text-decoration:none}
button{margin-top:.4rem} input[type=password]{padding:.4rem}
table{border-collapse:collapse} td,th{border:1px solid #ddd;padding:.3rem .6rem;text-align:left}
""".strip()


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


class BoardServer:
    """Serves one board over HTTP. Start/stop with the plant's serve()."""

    def __init__(self, board: Any, *, password: Optional[str] = None) -> None:
        self.board = board
        self.password = password
        self._sessions = set()
        self._lock = threading.Lock()
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def url(self) -> Optional[str]:
        if self._httpd is None:
            return None
        host, port = self._httpd.server_address[:2]
        display = "127.0.0.1" if host in ("0.0.0.0", "::") else host
        return "http://%s:%d" % (display, port)

    def start(self, host: str, port: int) -> str:
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            # -- helpers ---------------------------------------------------

            def _send(self, status: int, body: Any, content_type: str = "text/html; charset=utf-8",
                      headers: Optional[Dict[str, str]] = None) -> None:
                data = body.encode("utf-8") if isinstance(body, str) else body
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(data)

            def _redirect(self, location: str, headers: Optional[Dict[str, str]] = None) -> None:
                merged = {"Location": location}
                merged.update(headers or {})
                self._send(302, "", headers=merged)

            def _authed(self) -> bool:
                if not server.password:
                    return True
                raw = self.headers.get("Cookie") or ""
                jar = cookies.SimpleCookie()
                try:
                    jar.load(raw)
                except cookies.CookieError:
                    return False
                token = jar["board_session"].value if "board_session" in jar else ""
                with server._lock:
                    return token in server._sessions

            def _require_auth(self) -> bool:
                if self._authed():
                    return True
                self._redirect("/login")
                return False

            def _form(self) -> Dict[str, Any]:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                parsed = parse_qs(raw.decode("utf-8", "replace"))
                return {key: values[0] for key, values in parsed.items()}

            def _page(self, title: str, body: str) -> str:
                return ("<!doctype html><html><head><meta charset='utf-8'>"
                        "<meta http-equiv='refresh' content='5'>"
                        "<title>%s</title><style>%s</style></head><body>%s</body></html>"
                        % (_esc(title), _CSS, body))

            # -- pages -----------------------------------------------------

            def _board_page(self) -> None:
                tickets = server.board.list()
                logout = ('<form method="post" action="/logout" style="display:inline">'
                          '<button type="submit">Log out</button></form>') if server.password else ""
                parts = ["<h1>Factory board</h1><p>%s</p><div class='cols'>" % logout]
                for state, label in _COLUMNS:
                    in_lane = [t for t in tickets if t.get("state") == state]
                    parts.append("<section class='col'><h2>%s (%d)</h2>" % (_esc(label), len(in_lane)))
                    for ticket in in_lane:
                        parts.append(self._card(ticket))
                    parts.append("</section>")
                parts.append("</div>")
                self._send(200, self._page("Factory board", "".join(parts)))

            def _card(self, ticket: Dict[str, Any]) -> str:
                tid = quote(str(ticket["id"]))
                bits = ["<div class='card'><a href='/tickets/%s'><strong>%s</strong> %s</a>"
                        % (tid, _esc(ticket["id"]), _esc(ticket.get("title", "")))]
                meta = [ticket.get("kind", "ticket")]
                if ticket.get("status"):
                    meta.append(str(ticket["status"]))
                if ticket.get("labels"):
                    meta.append(", ".join(str(x) for x in ticket["labels"]))
                if ticket.get("lane") is not None:
                    meta.append("lane %s" % ticket["lane"])
                bits.append("<div class='meta'>%s</div>" % _esc(" · ".join(meta)))
                actions = ""
                if ticket.get("state") == "review":
                    actions = ("<form method='post' action='/gate/%s/approve'><button>Approve</button></form>"
                               "<form method='post' action='/gate/%s/reject'><button>Reject to triage</button></form>"
                               % (tid, tid))
                elif ticket.get("state") == "queued":
                    actions = "<form method='post' action='/claim/%s'><button>Claim</button></form>" % tid
                trail = ticket.get("trail") or []
                if trail:
                    bits.append("<div class='meta'>last: %s</div>" % _esc(_trail_line(trail[-1])))
                bits.append(actions + "</div>")
                return "".join(bits)

            def _ticket_page(self, ticket_id: str) -> None:
                ticket = server.board.get(ticket_id)
                if ticket is None:
                    self._send(404, self._page("Not found", "<h1>No such ticket</h1>"))
                    return
                rows = "".join(
                    "<tr><th>%s</th><td>%s</td></tr>" % (_esc(k), _esc(v))
                    for k, v in ticket.items() if k != "trail")
                trail = "".join("<li>%s</li>" % _esc(_trail_line(e)) for e in ticket.get("trail") or [])
                body = ("<p><a href='/'>← board</a></p><h1>%s — %s</h1><table>%s</table>"
                        "<h2>Trail</h2><ul>%s</ul>"
                        % (_esc(ticket["id"]), _esc(ticket.get("title", "")), rows, trail))
                self._send(200, self._page("Ticket %s" % ticket["id"], body))

            def _login_page(self, error: str = "") -> None:
                body = ("<h1>Factory board</h1>%s<form method='post' action='/login'>"
                        "<label>Password <input type='password' name='password' autofocus></label> "
                        "<button type='submit'>Log in</button></form>"
                        % ("<p>%s</p>" % _esc(error) if error else ""))
                self._send(401 if error else 200, self._page("Log in", body))

            # -- verbs -------------------------------------------------------

            def do_GET(self) -> None:  # noqa: N802
                path = urlparse(self.path).path
                if path == "/login":
                    if self._authed():
                        self._redirect("/")
                    else:
                        self._login_page()
                    return
                if not self._require_auth():
                    return
                if path == "/":
                    self._board_page()
                elif path == "/api/tickets":
                    self._send(200, json.dumps({"tickets": server.board.list()}), "application/json")
                elif path.startswith("/tickets/"):
                    self._ticket_page(unquote(path[len("/tickets/"):]))
                else:
                    self._send(404, self._page("Not found", "<h1>Not found</h1>"))

            def do_POST(self) -> None:  # noqa: N802
                path = urlparse(self.path).path
                if path == "/login":
                    given = str(self._form().get("password", ""))
                    if server.password and hmac.compare_digest(given, server.password):
                        token = secrets.token_hex(16)
                        with server._lock:
                            server._sessions.add(token)
                        self._redirect("/", {"Set-Cookie": "board_session=%s; HttpOnly; Path=/; SameSite=Lax" % token})
                    else:
                        self._login_page("Wrong password.")
                    return
                if not self._require_auth():
                    return
                if path == "/logout":
                    raw = self.headers.get("Cookie") or ""
                    jar = cookies.SimpleCookie()
                    try:
                        jar.load(raw)
                    except cookies.CookieError:
                        pass
                    token = jar["board_session"].value if "board_session" in jar else ""
                    with server._lock:
                        server._sessions.discard(token)
                    self._redirect("/login", {"Set-Cookie": "board_session=; HttpOnly; Path=/; Max-Age=0"})
                    return
                if path.startswith("/gate/") and (path.endswith("/approve") or path.endswith("/reject")):
                    ticket_id = unquote(path[len("/gate/"):].rsplit("/", 1)[0])
                    approved = path.endswith("/approve")
                    server.board.update(
                        ticket_id,
                        state="done" if approved else "triage",
                        trail={"event": "gate-dispose",
                               "disposition": "done" if approved else "triage",
                               "via": "served-board"})
                    self._redirect("/")
                    return
                if path.startswith("/claim/"):
                    ticket_id = unquote(path[len("/claim/"):])
                    current = server.board.get(ticket_id)
                    if current is not None and current.get("state") == "queued":
                        lanes = [t.get("lane") for t in server.board.list("in-flight")]
                        next_lane = 1 + max([x for x in lanes if isinstance(x, int)] or [-1])
                        server.board.claim(ticket_id, lane=next_lane)
                    self._redirect("/")
                    return
                self._send(404, self._page("Not found", "<h1>Not found</h1>"))

        self._httpd = ThreadingHTTPServer((host, port), Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True,
                                        name="circuitflow-board")
        self._thread.start()
        return self.url or ""

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None


def _trail_line(entry: Any) -> str:
    if isinstance(entry, dict):
        bits = [str(entry.get("event") or entry.get("station") or "")]
        for key in ("exit", "summary", "findings", "reason", "disposition"):
            if entry.get(key):
                bits.append("%s: %s" % (key, entry[key]))
        return " — ".join(b for b in bits if b)
    return str(entry)
