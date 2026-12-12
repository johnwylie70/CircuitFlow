"""The board, served by the plant itself (stdlib HTTP, no dependencies).

When a factory runs outside Circuitry there is no host board — so `serve()`
serves one: a direct port of the Circuitry factory board, server-rendered by
this process over the same board data. Same look (dark zinc lanes, the
Circuitry accent tints, 224px columns), same gestures (drag a card between
lanes; the gate lane's approve/reject), same config surface (the factory
config panel's fields, persisted to the project's `.circuitflow/config.json`
and read by the plant), and the provider lanes appear when connected
(GitHub/Jira integration settings present → their lane shows).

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
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, quote, unquote, urlparse


# Lane order + default names mirror Circuitry's derived lanes (renamable):
# In Progress (#90AAE4), Review (#E5A880), Approved (#98BE84, state "done").
_COLUMNS = (
    ("queued", "Queued", "#a1a1aa"),
    ("in-flight", "In Progress", "#90AAE4"),
    ("review", "Review", "#E5A880"),
    ("done", "Approved", "#98BE84"),
    ("triage", "Triage", "#E36558"),
)
_RENAMABLE = ("in-flight", "review", "done")

_CSS = """
*{box-sizing:border-box} body{font-family:system-ui,sans-serif;margin:0;color:#d4d4d8;background:#0c0c0e}
header{display:flex;align-items:center;gap:1rem;padding:.7rem 1rem;border-bottom:1px solid #27272a;background:#111113}
header h1{font-size:1rem;margin:0;font-weight:600} header .sub{color:#71717a;font-size:.8rem}
header nav{margin-left:auto;display:flex;gap:.5rem;align-items:center}
.btn{background:#27272a;border:1px solid #3f3f46;color:#d4d4d8;border-radius:6px;padding:.3rem .7rem;cursor:pointer;font-size:.8rem}
.btn:hover{background:#3f3f46} a{color:#90AAE4;text-decoration:none}
.cols{display:flex;gap:.6rem;padding:.8rem;align-items:flex-start;overflow-x:auto}
.col{width:224px;flex:0 0 224px;background:rgba(24,24,27,.55);border:1px solid #3f3f46;border-radius:8px;min-height:200px}
.col.drop{border-color:#90AAE4;background:rgba(144,170,228,.08)}
.col>h2{font-size:.82rem;margin:0;padding:.55rem .7rem;border-bottom:1px solid #3f3f46;font-weight:600;display:flex;gap:.45rem;align-items:center}
.col>h2 .dot{width:.55rem;height:.55rem;border-radius:999px;display:inline-block}
.col>h2 .count{margin-left:auto;color:#a1a1aa;font-weight:400}
.cards{padding:.5rem;display:flex;flex-direction:column;gap:.5rem}
.card{background:rgba(39,39,42,.6);border:1px solid rgba(63,63,70,.7);border-radius:6px;padding:.5rem;cursor:grab;font-size:.82rem}
.card:active{cursor:grabbing} .card:hover{border-color:#52525b}
.card .title{color:#f4f4f5;font-weight:500} .card a{color:inherit}
.chips{display:flex;gap:.3rem;flex-wrap:wrap;margin-top:.3rem}
.chip{font-size:.65rem;padding:.1rem .4rem;border-radius:4px;background:rgba(82,82,91,.6);color:#d4d4d8}
.chip.spec{background:rgba(152,190,132,.2);color:#98BE84}
.chip.p1{background:rgba(227,101,88,.2);color:#E36558}.chip.p2{background:rgba(229,168,128,.15);color:#E5A880}.chip.p3{background:rgba(144,170,228,.15);color:#90AAE4}
.meta{color:#71717a;font-size:.72rem;margin-top:.3rem}
.empty{color:#52525b;font-size:.78rem;padding:.4rem}
.panel{max-width:760px;margin:1.2rem auto;background:#18181b;border:1px solid #3f3f46;border-radius:10px;padding:1.2rem}
.panel h2{font-size:.95rem;margin:1.2rem 0 .5rem} .panel h2:first-child{margin-top:0}
.field{margin-bottom:.6rem} .field label{display:block;font-size:.72rem;color:#a1a1aa;margin-bottom:.2rem}
.field input[type=text],.field input[type=number],.field select,.field textarea{width:100%;background:#27272a;border:1px solid #3f3f46;border-radius:6px;color:#f4f4f5;padding:.45rem .6rem}
.field textarea{min-height:4.5rem} .check{display:flex;gap:.5rem;align-items:center;font-size:.82rem}
table{border-collapse:collapse} td,th{border:1px solid #27272a;padding:.35rem .7rem;text-align:left;font-size:.85rem}
.badge{background:rgba(253,232,154,.15);color:#FDE89A;font-size:.7rem;padding:.1rem .45rem;border-radius:999px}
""".strip()

_JS = """
document.querySelectorAll('.card[draggable="true"]').forEach(c=>{
  c.addEventListener('dragstart',e=>{e.dataTransfer.setData('text/plain',c.dataset.id);e.dataTransfer.effectAllowed='move';});
});
document.querySelectorAll('.col').forEach(col=>{
  if(col.dataset.state==='github' || col.dataset.state==='jira') return;
  col.addEventListener('dragover',e=>{e.preventDefault();col.classList.add('drop');});
  col.addEventListener('dragleave',()=>col.classList.remove('drop'));
  col.addEventListener('drop',e=>{
    e.preventDefault();col.classList.remove('drop');
    const id=e.dataTransfer.getData('text/plain'); if(!id) return;
    const body=new URLSearchParams({id:id,to:col.dataset.state});
    fetch('/move',{method:'POST',body:body}).then(()=>location.reload());
  });
});
""".strip()


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


class BoardConfig:
    """The factory config the served board edits — one JSON file in the project.

    Keys mirror Circuitry's FactoryConfigPanel/config-core so the same
    vocabulary travels both ways. Credentials are never stored here (env).
    """

    def __init__(self, path: Optional[Any] = None) -> None:
        self.path = Path(path).expanduser() if path else None
        self._lock = threading.Lock()
        self._data: Dict[str, Any] = {}
        if self.path is not None and self.path.is_file():
            try:
                self._data = json.loads(self.path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                self._data = {}

    def all(self) -> Dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._data))

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data.get(key, default)

    def save(self, values: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            self._data.update(values)
            if self.path is not None:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
            return json.loads(json.dumps(self._data))

    def lane_names(self) -> Dict[str, str]:
        names = self.get("laneNames") or {}
        return {k: v for k, v in names.items() if v} if isinstance(names, dict) else {}

    def integrations(self) -> Dict[str, Any]:
        raw = self.get("integrations") or {}
        return raw if isinstance(raw, dict) else {}

    def connected_lanes(self) -> List[str]:
        """Provider lanes that appear because an integration is connected."""
        lanes: List[str] = []
        integrations = self.integrations()
        github = integrations.get("github") or {}
        if github.get("enabled"):
            lanes.append("github")
        jira = integrations.get("jira") or {}
        if jira.get("enabled") and jira.get("site") and jira.get("project"):
            lanes.append("jira")
        return lanes


class BoardServer:
    """Serves one board over HTTP. Start/stop with the plant's serve()."""

    def __init__(self, board: Any, *, password: Optional[str] = None,
                 config: Optional[BoardConfig] = None, project_label: Optional[str] = None) -> None:
        self.board = board
        self.password = password
        self.config = config or BoardConfig()
        self.project_label = project_label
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

    # -- moves (shared by drag, buttons, and tests) ---------------------------

    def move(self, ticket_id: str, to_state: str) -> Dict[str, Any]:
        """A human move between lanes. Same gestures as Circuitry's board."""
        ticket = self.board.get(ticket_id)
        if ticket is None:
            raise KeyError("no such ticket: %r" % ticket_id)
        trail: Dict[str, Any] = {"event": "manual-move", "to": to_state, "via": "served-board"}
        if to_state == "in-flight" and ticket.get("state") == "queued":
            lanes = [t.get("lane") for t in self.board.list("in-flight")]
            next_lane = 1 + max([x for x in lanes if isinstance(x, int)] or [-1])
            return self.board.claim(ticket_id, lane=next_lane)
        if to_state == "review":
            trail = {"event": "gate-park", "via": "served-board", "manual": True}
        if to_state == "done" and ticket.get("state") == "review":
            trail = {"event": "gate-dispose", "disposition": "done", "via": "served-board"}
        if to_state == "triage" and ticket.get("state") == "review":
            trail = {"event": "gate-dispose", "disposition": "triage", "via": "served-board"}
        return self.board.update(ticket_id, state=to_state, trail=trail)

    def start(self, host: str, port: int) -> str:
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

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
                jar = cookies.SimpleCookie()
                try:
                    jar.load(self.headers.get("Cookie") or "")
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
                raw = self.rfile.read(length).decode("utf-8", "replace") if length else ""
                return {k: v[0] for k, v in parse_qs(raw).items()}

            def _page(self, title: str, body: str, js: str = "") -> str:
                return ("<!doctype html><html><head><meta charset='utf-8'>"
                        "<meta http-equiv='refresh' content='8'>"
                        "<title>%s</title><style>%s</style></head><body>%s%s</body></html>"
                        % (_esc(title), _CSS, body, ("<script>%s</script>" % js) if js else ""))

            def _header(self, active: str) -> str:
                tickets = server.board.list()
                attention = sum(1 for t in tickets if t.get("state") == "review")
                badge = ("<span class='badge'>%d at gate</span>" % attention) if attention else ""
                logout = ('<form method="post" action="/logout" style="display:inline">'
                          '<button class="btn" type="submit">Log out</button></form>') if server.password else ""
                return ("<header><h1>Factory board</h1>"
                        "<span class='sub'>%s</span>%s"
                        "<nav><a class='btn' href='/'>Board</a>"
                        "<a class='btn' href='/config'>Config</a>%s</nav></header>"
                        % (_esc(server.project_label or ""), badge, logout))

            # -- board page ---------------------------------------------------

            def _board_page(self) -> None:
                tickets = server.board.list()
                names = server.config.lane_names()
                columns: List[tuple] = []
                for state, default_name, tint in _COLUMNS:
                    # Queued first (the intake list), provider lanes slot in
                    # after it when connected, then the derived lanes.
                    columns.append((state, names.get(state, default_name), tint))
                    if state == "queued":
                        for provider in server.config.connected_lanes():
                            label = "GitHub Issues" if provider == "github" else "Jira"
                            columns.append((provider, label, "#a1a1aa"))
                parts = [self._header("board"), "<div class='cols'>"]
                for state, label, tint in columns:
                    if state in ("github", "jira"):
                        parts.append(
                            "<section class='col' data-state='%s'><h2><span class='dot' style='background:%s'></span>%s"
                            "<span class='count'>0</span></h2><div class='cards'>"
                            "<div class='empty'>Connected — the %s mirroring adapter is a pending slice.</div>"
                            "</div></section>" % (state, tint, _esc(label), _esc("GitHub" if state == "github" else "Jira")))
                        continue
                    in_lane = [t for t in tickets if t.get("state") == state]
                    parts.append("<section class='col' data-state='%s'><h2><span class='dot' style='background:%s'></span>%s"
                                 "<span class='count'>%d</span></h2><div class='cards'>"
                                 % (state, tint, _esc(label), len(in_lane)))
                    for ticket in in_lane:
                        parts.append(self._card(ticket))
                    if not in_lane:
                        parts.append("<div class='empty'>Nothing here</div>")
                    parts.append("</div></section>")
                parts.append("</div>")
                self._send(200, self._page("Factory board", "".join(parts), _JS))

            def _card(self, ticket: Dict[str, Any]) -> str:
                tid = quote(str(ticket["id"]))
                bits = ["<div class='card' draggable='true' data-id='%s'><a href='/tickets/%s'>"
                        "<span class='title'>%s</span></a>" % (_esc(ticket["id"]), tid, _esc(ticket.get("title", "")))]
                chips = []
                if ticket.get("kind") == "spec":
                    chips.append("<span class='chip spec'>spec</span>")
                priority = ticket.get("priority")
                if priority in (1, 2, 3):
                    chips.append("<span class='chip p%d'>P%d</span>" % (priority, priority))
                for label in ticket.get("labels") or []:
                    chips.append("<span class='chip'>%s</span>" % _esc(label))
                if ticket.get("status"):
                    chips.append("<span class='chip'>%s</span>" % _esc(ticket["status"]))
                if chips:
                    bits.append("<div class='chips'>%s</div>" % "".join(chips))
                meta = []
                if ticket.get("lane") is not None:
                    meta.append("lane %s" % ticket["lane"])
                if ticket.get("depends_on"):
                    meta.append("after %s" % ", ".join(str(d) for d in ticket["depends_on"]))
                if meta:
                    bits.append("<div class='meta'>%s</div>" % _esc(" · ".join(meta)))
                actions = ""
                if ticket.get("state") == "review":
                    actions = ("<form method='post' action='/gate/%s/approve'><button class='btn'>Approve</button></form>"
                               "<form method='post' action='/gate/%s/reject'><button class='btn'>Reject to triage</button></form>"
                               % (tid, tid))
                elif ticket.get("state") == "queued":
                    actions = "<form method='post' action='/claim/%s'><button class='btn'>Claim</button></form>" % tid
                trail = ticket.get("trail") or []
                if trail:
                    bits.append("<div class='meta'>%s</div>" % _esc(_trail_line(trail[-1])))
                bits.append(actions + "</div>")
                return "".join(bits)

            def _ticket_page(self, ticket_id: str) -> None:
                ticket = server.board.get(ticket_id)
                if ticket is None:
                    self._send(404, self._page("Not found", self._header("") + "<div class='panel'><h1>No such ticket</h1></div>"))
                    return
                rows = "".join("<tr><th>%s</th><td>%s</td></tr>" % (_esc(k), _esc(v))
                               for k, v in ticket.items() if k != "trail")
                trail = "".join("<li>%s</li>" % _esc(_trail_line(e)) for e in ticket.get("trail") or [])
                body = (self._header("") + "<div class='panel'><p><a href='/'>← board</a></p>"
                        "<h1>%s — %s</h1><table>%s</table><h2>Trail</h2><ul>%s</ul></div>"
                        % (_esc(ticket["id"]), _esc(ticket.get("title", "")), rows, trail))
                self._send(200, self._page("Ticket %s" % ticket["id"], body))

            # -- config page ----------------------------------------------------

            def _config_page(self, saved: bool = False) -> None:
                cfg = server.config.all()
                integrations = cfg.get("integrations") or {}
                github = integrations.get("github") or {}
                jira = integrations.get("jira") or {}

                def text(key, label, value="", kind="text", hint=""):
                    return ("<div class='field'><label>%s%s</label>"
                            "<input type='%s' name='%s' value='%s'></div>"
                            % (_esc(label), (" — " + _esc(hint)) if hint else "", kind, key, _esc(value)))
                def area(key, label, value=""):
                    return ("<div class='field'><label>%s</label>"
                            "<textarea name='%s'>%s</textarea></div>" % (_esc(label), key, _esc(value)))
                def check(key, label, checked, hint=""):
                    return ("<div class='field check'><input type='checkbox' name='%s' value='1'%s> "
                            "<span>%s%s</span></div>" % (key, " checked" if checked else "",
                                                         _esc(label), (" — " + _esc(hint)) if hint else ""))
                def select(key, label, options, value):
                    opts = "".join("<option value='%s'%s>%s</option>" % (_esc(v), " selected" if v == value else "", _esc(v))
                                   for v in options)
                    return "<div class='field'><label>%s</label><select name='%s'>%s</select></div>" % (_esc(label), key, opts)

                names = cfg.get("laneNames") or {}
                body = "".join([
                    self._header("config"),
                    "<div class='panel'><h1>Factory config</h1>",
                    "<p class='meta'>Saved to the project (.circuitflow/config.json) and read by the plant. "
                    "Credentials stay in the environment.</p>",
                    "<p class='badge'>Saved</p>" if saved else "",
                    "<form method='post' action='/config'>",
                    "<h2>Project folder</h2><p>%s</p>" % _esc(server.project_label or "(embedded board)"),
                    "<h2>Models</h2>",
                    text("model", "Main model", cfg.get("model", ""), hint="binding name in CONFIG; empty = default"),
                    text("utilityModel", "Utility model", cfg.get("utilityModel", ""), hint="empty = main model"),
                    text("fallbackModel", "Fallback model", cfg.get("fallbackModel", ""), hint="empty = none"),
                    "<h2>Station limits</h2>",
                    text("maxSteps", "Max steps", cfg.get("maxSteps", ""), kind="number", hint="empty = app default"),
                    text("maxDuration", "Max duration (min)", cfg.get("maxDuration", ""), kind="number", hint="empty = 60"),
                    text("loopbackRetries", "Loop-back retries", cfg.get("loopbackRetries", ""), kind="number", hint="empty = 3"),
                    check("maximizeThroughput", "Maximize throughput", cfg.get("maximizeThroughput", True) is not False,
                          "pipeline mode; unchecked = batch-at-gate mode"),
                    "<h2>Instructions</h2>",
                    area("houseRules", "House rules (every station)", cfg.get("houseRules", "")),
                    area("localTestStrategy", "Local test strategy (Validate/Review)", cfg.get("localTestStrategy", "")),
                    area("cloudTestStrategy", "Cloud test strategy (Validate/Review)", cfg.get("cloudTestStrategy", "")),
                    select("environment", "Environment", ["local", "cloud"], cfg.get("environment", "local")),
                    "<h2>Worktrees</h2>",
                    select("worktreeScope", "Worktree scope", ["ticket", "spec", "release"], cfg.get("worktreeScope", "ticket")),
                    text("maxWorktrees", "Max worktrees", cfg.get("maxWorktrees", ""), kind="number"),
                    "<h2>Lane names</h2>",
                    text("laneName-in-flight", "In-flight lane", names.get("in-flight", "")),
                    text("laneName-review", "Review lane", names.get("review", "")),
                    text("laneName-done", "Done lane", names.get("done", "")),
                    "<h2>GitHub integration</h2>",
                    check("github-enabled", "GitHub Issues lane connected", bool(github.get("enabled"))),
                    text("github-repo", "Repo override", github.get("repo", ""), hint="owner/name; empty = bound folder remote"),
                    area("github-extraRepos", "Additional repos (one per line)",
                         "\n".join(github.get("extraRepos") or [])),
                    text("github-pollSeconds", "Poll seconds", github.get("pollSeconds", ""), kind="number"),
                    "<h2>Jira integration</h2>",
                    check("jira-enabled", "Jira lane connected", bool(jira.get("enabled"))),
                    text("jira-site", "Site", jira.get("site", ""), hint="e.g. acme.atlassian.net"),
                    text("jira-project", "Project", jira.get("project", "")),
                    text("jira-type", "Issue type", jira.get("type", "")),
                    text("jira-statusMap-claimed", "Status on claimed", (jira.get("statusMap") or {}).get("claimed", "")),
                    text("jira-statusMap-inProgress", "Status on in-progress", (jira.get("statusMap") or {}).get("inProgress", "")),
                    text("jira-watchStatuses", "Watch statuses (comma-separated)",
                         ", ".join(jira.get("watchStatuses") or [])),
                    "<p class='meta'>Credentials come from the environment (JIRA_EMAIL / JIRA_API_TOKEN, gh token) — never stored here.</p>",
                    "<button class='btn' type='submit'>Save config</button></form></div>",
                ])
                self._send(200, self._page("Factory config", body))

            def _save_config(self, form: Dict[str, Any]) -> None:
                def num(key):
                    raw = (form.get(key) or "").strip()
                    return int(raw) if raw.isdigit() else None
                def lines(key):
                    return [ln.strip() for ln in (form.get(key) or "").splitlines() if ln.strip()]
                lane_names = {
                    "in-flight": (form.get("laneName-in-flight") or "").strip(),
                    "review": (form.get("laneName-review") or "").strip(),
                    "done": (form.get("laneName-done") or "").strip(),
                }
                values: Dict[str, Any] = {
                    "model": (form.get("model") or "").strip() or None,
                    "utilityModel": (form.get("utilityModel") or "").strip() or None,
                    "fallbackModel": (form.get("fallbackModel") or "").strip() or None,
                    "maxSteps": num("maxSteps"),
                    "maxDuration": num("maxDuration"),
                    "loopbackRetries": num("loopbackRetries"),
                    "maximizeThroughput": form.get("maximizeThroughput") == "1",
                    "houseRules": form.get("houseRules", ""),
                    "localTestStrategy": form.get("localTestStrategy", ""),
                    "cloudTestStrategy": form.get("cloudTestStrategy", ""),
                    "environment": form.get("environment", "local"),
                    "worktreeScope": form.get("worktreeScope", "ticket"),
                    "maxWorktrees": num("maxWorktrees"),
                    "laneNames": {k: v for k, v in lane_names.items() if v},
                    "integrations": {
                        "github": {
                            "enabled": form.get("github-enabled") == "1",
                            "repo": (form.get("github-repo") or "").strip(),
                            "extraRepos": lines("github-extraRepos"),
                            "pollSeconds": num("github-pollSeconds"),
                        },
                        "jira": {
                            "enabled": form.get("jira-enabled") == "1",
                            "site": (form.get("jira-site") or "").strip(),
                            "project": (form.get("jira-project") or "").strip(),
                            "type": (form.get("jira-type") or "").strip(),
                            "statusMap": {
                                "claimed": (form.get("jira-statusMap-claimed") or "").strip(),
                                "inProgress": (form.get("jira-statusMap-inProgress") or "").strip(),
                            },
                            "watchStatuses": [s.strip() for s in (form.get("jira-watchStatuses") or "").split(",") if s.strip()],
                        },
                    },
                }
                server.config.save(values)
                self._config_page(saved=True)

            def _login_page(self, error: str = "") -> None:
                body = (self._header("") + "<div class='panel'><h1>Factory board</h1>%s"
                        "<form method='post' action='/login'><div class='field'><label>Password</label>"
                        "<input type='password' name='password' autofocus></div>"
                        "<button class='btn' type='submit'>Log in</button></form></div>"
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
                elif path == "/config":
                    self._config_page()
                elif path == "/api/tickets":
                    self._send(200, json.dumps({"tickets": server.board.list()}), "application/json")
                elif path.startswith("/tickets/"):
                    self._ticket_page(unquote(path[len("/tickets/"):]))
                else:
                    self._send(404, self._page("Not found", self._header("") + "<div class='panel'><h1>Not found</h1></div>"))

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
                form = self._form()
                if path == "/logout":
                    jar = cookies.SimpleCookie()
                    try:
                        jar.load(self.headers.get("Cookie") or "")
                    except cookies.CookieError:
                        pass
                    token = jar["board_session"].value if "board_session" in jar else ""
                    with server._lock:
                        server._sessions.discard(token)
                    self._redirect("/login", {"Set-Cookie": "board_session=; HttpOnly; Path=/; Max-Age=0"})
                    return
                if path == "/config":
                    self._save_config(form)
                    return
                if path == "/move":
                    ticket_id = form.get("id", "")
                    to_state = form.get("to", "")
                    if to_state in ("queued", "in-flight", "review", "done", "triage"):
                        server.move(ticket_id, to_state)
                    self._redirect("/")
                    return
                if path.startswith("/claim/"):
                    server.move(unquote(path[len("/claim/"):]), "in-flight")
                    self._redirect("/")
                    return
                if path.startswith("/gate/"):
                    ticket_id = unquote(path[len("/gate/"):].rsplit("/", 1)[0])
                    server.move(ticket_id, "done" if path.endswith("/approve") else "triage")
                    self._redirect("/")
                    return
                self._send(404, self._page("Not found", self._header("") + "<div class='panel'><h1>Not found</h1></div>"))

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
