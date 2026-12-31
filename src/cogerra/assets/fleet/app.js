/* Fleet Manager console.
 *
 * A single client-rendered shell over the Fleet Manager JSON API
 * (GET /api/fleet/snapshot + the /api/fleet/* mutation endpoints).
 * The server ships this file plus app.css and nothing else: every page
 * renders from the snapshot, mutations POST and then re-render the view
 * in place — no full-page reloads, no blocking browser dialogs, no typed
 * IDs (tests/test_fleet.py guards both absences).
 *
 * Boot contract (window.__FLEET_BOOT__, set by fleet_ui.py):
 *   { name, version, snapshot }  — a non-null snapshot means "baked
 *   preview": render it, skip SSE/polling, refuse mutations.
 */
(() => {
  "use strict";

  const BOOT = window.__FLEET_BOOT__ || {};
  const BAKED = !!BOOT.snapshot;

  /* ---------- helpers -------------------------------------------------- */

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  function esc(v) {
    return String(v == null ? "" : v)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function shortRef(ref) { return String(ref || "").split(":").pop(); }

  function ago(ts) {
    if (!ts) return "";
    const s = Math.max(0, Date.now() / 1000 - Number(ts));
    if (s < 60) return "just now";
    if (s < 3600) return Math.floor(s / 60) + "m ago";
    if (s < 86400) return Math.floor(s / 3600) + "h ago";
    if (s < 7 * 86400) return Math.floor(s / 86400) + "d ago";
    return new Date(Number(ts) * 1000).toLocaleDateString();
  }

  const PALETTE = ["#38bdf8", "#c084fc", "#4ade80", "#fbbf24", "#fb7185",
                   "#22d3ee", "#f59e0b", "#a3e635", "#f472b6", "#818cf8"];

  function colorFor(ref) {
    const s = String(ref || "");
    let h = 2166136261;
    for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); }
    return PALETTE[(h >>> 0) % PALETTE.length];
  }

  /* ---------- lane model -------------------------------------------------
   * Mirrors the factory board's column rules (board_server._column_for):
   * derived states win over the shelf a ticket rests on. */

  const LANES = [
    { key: "specs", label: "Specs" },
    { key: "backlog", label: "Backlog" },
    { key: "triage", label: "Triage" },
    { key: "queued", label: "Queued" },
    { key: "in-flight", label: "In progress" },
    { key: "review", label: "Review" },
    { key: "done", label: "Done" },
    { key: "shipped", label: "Shipped" },
    { key: "other", label: "Other lanes" },
  ];
  const DERIVED = ["in-flight", "review", "done", "triage"];
  const FM_LANES = LANES.filter(l => l.key !== "shipped" && l.key !== "other");

  /* ticket.move payloads per target lane (what the factory board expects). */
  const MOVE = {
    specs: { to_list: "specs", to_state: "queued" },
    backlog: { to_list: "Backlog", to_state: "queued" },
    triage: { to_list: "Triage", to_state: "triage" },
    queued: { to_list: "Queued", to_state: "queued" },
    "in-flight": { to_state: "in-flight" },
    review: { to_state: "review" },
    done: { to_state: "done" },
  };

  function ticketLane(t) {
    const st = String(t.state || "").toLowerCase();
    if (DERIVED.includes(st)) return st;
    const listed = String(t.list || "").toLowerCase();
    for (const l of LANES) if (listed === l.key) return l.key;
    if (t.kind === "spec") return "specs";
    if (!listed) return "queued";
    return "other";
  }

  /** The ticket's actual lane on its own board: derived state wins, then the
   *  raw list key (provider lanes, custom lists, release lanes), so a
   *  factory's strip can show the lanes it really carries. */
  function rawLane(t) {
    const st = String(t.state || "").toLowerCase();
    if (DERIVED.includes(st)) return st;
    const listed = String(t.list || "").toLowerCase();
    if (listed) return listed;
    if (t.kind === "spec") return "specs";
    return "queued";
  }

  function fmLaneState(lane) {
    return ["backlog", "specs", "queued"].includes(lane) ? "queued" : lane;
  }

  /** Short mode gloss for gesture affordances (tooltips). */
  function modeShort(execution) {
    return {
      manned: "manned team — triage assignment",
      autonomous: "autonomous — files to Backlog",
      hybrid: "hybrid — humans hold Triage and the gate",
      qa: "QA factory — verdicts route back",
    }[String(execution || "")] || "factory";
  }

  /** What a move/assignment means for this factory's execution mode — the
   *  drag semantics differ by mode, so say so where the gesture happens. */
  function modeHint(execution) {
    const hint = {
      manned: "Manned team: moving work into their Triage assigns it to people; they acknowledge it on their board.",
      autonomous: "Autonomous plant: filings land in Backlog and the plant claims on its own cadence.",
      hybrid: "Hybrid: the plant claims Queued; humans hold Triage and the gate.",
      qa: "QA factory: verdicts return as tickets; a failure routes to the origin's Triage and the epic.",
    }[String(execution || "")];
    return hint ? "<p class='faint' style='font-size:12px;margin:.2rem 0 0'>" + esc(hint) + "</p>" : "";
  }

  /* ---------- state ------------------------------------------------------ */

  let S = BOOT.snapshot || null;

  const ui = {
    page: "overview",
    drawer: null,          // { kind: "ticket"|"fm", key }
    search: "",
    showEmpty: false,
    expanded: {},          // "lane" -> true
    editingEpic: null,
    editingBacklog: null,
    mapZoom: 0,
    msgFactory: "",
  };

  /* ---------- api client -------------------------------------------------- */

  async function api(method, path, body) {
    const opts = { method, headers: {} };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const r = await fetch(path, opts);
    if (r.status === 401) {
      location.href = "/login?next=" + encodeURIComponent(location.pathname + location.search);
      throw new Error("Please log in.");
    }
    if (!r.ok) {
      let msg = "HTTP " + r.status;
      try { const j = await r.json(); if (j && j.error) msg = String(j.error); } catch (_) { /* not json */ }
      throw new Error(msg);
    }
    if (r.status === 204) return null;
    const ct = r.headers.get("Content-Type") || "";
    return ct.includes("json") ? r.json() : r.text();
  }

  async function refresh() {
    if (BAKED) return;
    S = await api("GET", "/api/fleet/snapshot");
    render();
  }

  /* Run a mutation, then re-render. Errors surface as toasts, never silence. */
  async function mutate(fn, okMsg) {
    if (BAKED) { toast("This is a read-only preview.", "info"); return null; }
    try {
      const res = await fn();
      await refresh();
      noticeRefusals();
      if (okMsg) toast(okMsg, "ok");
      return res;
    } catch (e) {
      toast(e.message || String(e), "error");
      return null;
    }
  }

  /* Factories apply actions asynchronously; a refused gesture (e.g. a
   * Fleet-to-Queued move without the grant) only shows up as a rejected
   * action after delivery. Surface those. */
  const seenRefusals = new Set();
  function noticeRefusals() {
    if (!S) return;
    (S.actions || []).forEach(a => {
      if (a.status !== "rejected" || seenRefusals.has(a.action_id)) return;
      seenRefusals.add(a.action_id);
      if (Date.now() / 1000 - Number(a.created_at || 0) > 300) return;
      const res = a.result && typeof a.result === "object" ? a.result : {};
      toast(shortRef(a.factory_ref) + " refused " + a.kind + ": " +
            (res.reason || res.error || "no reason given"), "error");
    });
  }

  /* ---------- toasts & modal ------------------------------------------------ */

  function toast(msg, kind) {
    const host = $("#toasts");
    if (!host) return;
    const t = document.createElement("div");
    t.className = "toast " + (kind || "info");
    t.innerHTML = '<div class="tx">' + esc(msg) + '</div><button class="x" title="Dismiss" aria-label="Dismiss">×</button>';
    t.querySelector(".x").onclick = () => t.remove();
    host.appendChild(t);
    setTimeout(() => t.remove(), kind === "error" ? 9000 : 4000);
  }

  function confirmDlg(opts) {
    return new Promise((resolve) => {
      const back = document.createElement("div");
      back.className = "modal-backdrop";
      back.innerHTML =
        '<div class="modal" role="dialog" aria-modal="true"><h3>' + esc(opts.title || "Are you sure?") + "</h3>" +
        (opts.body ? "<p>" + esc(opts.body) + "</p>" : "") +
        '<div class="mactions"><button type="button" class="btn ghost" data-no>Cancel</button>' +
        '<button type="button" class="' + (opts.danger ? "btn danger" : "btn") + '" data-yes>' +
        esc(opts.confirmLabel || "Confirm") + "</button></div></div>";
      const done = (v) => {
        back.remove();
        document.removeEventListener("keydown", onKey, true);
        resolve(v);
      };
      const onKey = (e) => { if (e.key === "Escape") { e.stopPropagation(); done(false); } };
      back.addEventListener("click", (e) => { if (e.target === back) done(false); });
      back.querySelector("[data-no]").onclick = () => done(false);
      back.querySelector("[data-yes]").onclick = () => done(true);
      document.addEventListener("keydown", onKey, true);
      document.body.appendChild(back);
      back.querySelector("[data-yes]").focus();
    });
  }

  /* ---------- router --------------------------------------------------------- */

  const ROUTES = {
    "/": "overview", "/attention": "overview",
    "/board": "board",
    "/design": "design",
    "/specs": "specs", "/master": "specs",
    "/releases": "releases",
    "/factories": "factories",
    "/messages": "messages",
    "/activity": "activity",
    "/keys": "keys",
  };

  const NAV = [
    { page: "overview", path: "/", label: "Overview" },
    { page: "board", path: "/board", label: "Board" },
    { page: "design", path: "/design", label: "Design" },
    { page: "specs", path: "/specs", label: "Specs &amp; backlog" },
    { page: "releases", path: "/releases", label: "Releases" },
    { sep: true },
    { page: "factories", path: "/factories", label: "Factories" },
    { page: "messages", path: "/messages", label: "Messages" },
    { page: "activity", path: "/activity", label: "Activity" },
    { page: "keys", path: "/keys", label: "Keys" },
  ];

  function navigate(path) {
    if (path !== location.pathname) {
      history.pushState({}, "", path);
      ui.page = ROUTES[path] || "overview";
    }
    render();
    window.scrollTo(0, 0);
  }

  window.addEventListener("popstate", () => {
    ui.page = ROUTES[location.pathname] || "overview";
    render();
  });

  /* ---------- derived data ---------------------------------------------------- */

  function factories() { return (S && S.factories) || []; }

  function findFactory(ref) { return factories().find(f => f.factory_ref === ref) || null; }

  function findTicket(ref, id) {
    const f = findFactory(ref);
    if (!f) return null;
    return (f.tickets || []).find(t => String(t.id) === String(id)) || null;
  }

  function findFm(id) { return ((S && S.board) || []).find(t => String(t.id) === String(id)) || null; }

  function backlogByTicket() {
    const m = {};
    ((S && S.backlog) || []).forEach(b => { if (b.ticket_id) m[String(b.ticket_id)] = b; });
    return m;
  }

  function attentionGroups() {
    const g = { triage: [], review: [], stale: [], pending: [] };
    ((S && S.attention) || []).forEach(a => {
      const st = String((a.ticket || {}).state || "").toLowerCase();
      if (st === "triage") g.triage.push(a);
      else if (st === "review") g.review.push(a);
    });
    factories().forEach(f => { if (f.stale) g.stale.push(f); });
    ((S && S.actions) || []).forEach(a => { if (a.status === "pending") g.pending.push(a); });
    g.total = g.triage.length + g.review.length + g.stale.length + g.pending.length;
    return g;
  }

  /* ---------- shell rendering ---------------------------------------------------- */

  function drawTop() {
    const facs = factories();
    const online = facs.filter(f => !f.stale).length;
    const stale = facs.length - online;
    const att = attentionGroups();
    const navHtml = NAV.map(n => n.sep
      ? '<span class="navsep" aria-hidden="true"></span>'
      : '<a href="' + n.path + '" data-nav class="' + (ui.page === n.page ? "active" : "") + '">' + n.label + "</a>"
    ).join("");
    $("#top").innerHTML =
      "<header class='topbar'>" +
      "<img class='logo' src='/logo.png' alt='' onerror=\"this.style.display='none'\">" +
      "<span class='wordmark'>" + esc(BOOT.name || "Fleet Manager") + "</span>" +
      "<nav class='mainnav' aria-label='Main'>" + navHtml + "</nav>" +
      "<div class='topright'>" +
      "<span class='healthchips'>" +
      "<a class='hchip ok' href='/' data-nav title='Factories in contact recently'><b>" + online + "</b> online</a>" +
      "<a class='hchip" + (stale ? " bad" : "") + "' href='/factories' data-nav title='Factories not reporting'><b>" + stale + "</b> stale</a>" +
      "<a class='hchip" + (att.total ? " warn" : "") + "' href='/' data-nav title='Tickets and factories needing a human'><b>" + att.total + "</b> need attention</a>" +
      "</span>" +
      "<button type='button' class='btn ghost sm' data-act='sync' title='Pull every factory now'>Sync now</button>" +
      "</div></header>";
  }

  function render() {
    if (!S) {
      $("#app").innerHTML = "<div class='skeleton'>Loading fleet…</div>";
      return;
    }
    drawTop();
    const view = VIEWS[ui.page] || VIEWS.overview;
    $("#app").innerHTML = view();
    afterRender();
    drawDrawer();
  }

  function afterRender() {
    if (ui.page === "overview") mapZoomApply();
    if (ui.page === "messages" && ui.msgFactory) fillTicketSelect(ui.msgFactory, "");
    applySearch();
    applyActivityFilter();
  }

  /* ---------- views --------------------------------------------------------------- */

  const VIEWS = { overview: vOverview, board: vBoard, design: vDesign, specs: vSpecs, releases: vReleases,
                   factories: vFactories, messages: vMessages, activity: vActivity, keys: vKeys };

  function pageHead(title, sub) {
    return "<div class='pagehead'><h1>" + title + "</h1>" + (sub ? "<p>" + sub + "</p>" : "") + "</div>";
  }

  /* ----- Overview: fleet map + attention ----- */

  function vOverview() {
    const g = attentionGroups();
    return pageHead("Overview",
        "The fleet at a glance: where every factory stands, and what needs a human right now.") +
      "<div class='card'><h2>Fleet map <span class='spacer'></span>" +
      "<small>factories report events up · the manager pushes work down</small></h2>" +
      mapCard() + "</div>" +
      "<div class='card' id='attention'><h2>Needs attention" +
      (g.total ? " <span class='cnt stagepill'>" + g.total + "</span>" : "") + "</h2>" +
      attentionBody(g) + "</div>";
  }

  function attentionBody(g) {
    const parts = [];
    const group = (title, rows) => rows.length
      ? "<div class='attgroup'><h3>" + title + " <span class='cnt'>" + rows.length + "</span></h3>" + rows.join("") + "</div>"
      : "";
    parts.push(group("Waiting on triage", g.triage.map(a => {
      const t = a.ticket || {};
      const f = findFactory(a.factory_ref);
      return "<div class='attrow' data-act='open-ticket' data-kind='ticket' data-factory='" + esc(a.factory_ref) +
        "' data-ticket='" + esc(t.id) + "'><span class='statedot " + (f && f.stale ? "st-stale" : "st-run") + "'></span>" +
        "<span class='fbadge' style='background:" + colorFor(a.factory_ref) + "'>" + esc(shortRef(a.factory_ref)) + "</span>" +
        "<span class='ttl'>" + esc(t.title || t.id) + "</span>" +
        (t.important ? "<span class='star'>★</span>" : "") +
        "<span class='openbtn'>Open</span></div>";
    })));
    parts.push(group("Waiting at review", g.review.map(a => {
      const t = a.ticket || {};
      return "<div class='attrow' data-act='open-ticket' data-kind='ticket' data-factory='" + esc(a.factory_ref) +
        "' data-ticket='" + esc(t.id) + "'><span class='statedot st-idle'></span>" +
        "<span class='fbadge' style='background:" + colorFor(a.factory_ref) + "'>" + esc(shortRef(a.factory_ref)) + "</span>" +
        "<span class='ttl'>" + esc(t.title || t.id) + "</span><span class='openbtn'>Open</span></div>";
    })));
    parts.push(group("Offline factories", g.stale.map(f =>
      "<div class='attrow' data-act='goto-factory' data-ref='" + esc(f.factory_ref) + "'>" +
      "<span class='statedot st-stale'></span><span class='ttl'>" + esc(f.name || shortRef(f.factory_ref)) +
      " <span class='faint'>· last seen " + esc(ago(f.last_seen_at)) + "</span></span>" +
      "<span class='openbtn'>Inspect</span></div>")));
    parts.push(group("Awaiting delivery", g.pending.map(a =>
      "<div class='attrow static'><span class='statuschip pending'>pending</span>" +
      "<span class='ttl'>" + esc(a.kind) + " → " + esc(shortRef(a.factory_ref)) +
      (a.ticket_id ? " · " + esc(a.ticket_id) : "") + "</span>" +
      "<span class='when'>" + esc(ago(a.created_at)) + "</span></div>")));
    if (!parts.some(Boolean)) {
      return "<p class='muted'>Nothing needs attention — the fleet is flowing.</p>";
    }
    return parts.join("");
  }

  /* ----- Fleet graph (hub-and-spoke SVG; status map + Design view) ----- */

  function mapCard() {
    return fleetSvg(false);
  }

  function designCard() {
    return fleetSvg(true);
  }

  function fleetSvg(showDesign) {
    const facs = factories();
    if (!facs.length) {
      return "<p class='muted'>No factories yet — add one under <a href='/factories' data-nav>Factories</a> → Connections.</p>";
    }
    const edges = (S.flow && S.flow.edges) || [];
    const byShort = {};
    facs.forEach(f => { byShort[shortRef(f.factory_ref)] = f; byShort[f.factory_ref] = f; });
    const incoming = new Set(edges.map(e => String(e.to || "")));
    const right = facs.filter(f => incoming.has(shortRef(f.factory_ref)) || incoming.has(f.factory_ref));
    const left = facs.filter(f => !right.includes(f));
    const pos = {};
    left.forEach((f, i) => { pos[f.factory_ref] = [60, 40 + i * 104]; });
    right.forEach((f, i) => { pos[f.factory_ref] = [880, 40 + i * 104]; });
    const rows = Math.max(left.length, right.length, 1);
    const hub = [470, 40 + rows * 52 - 34];
    const vbH = Math.max(420, 40 + rows * 104 + 40);

    const now = Date.now() / 1000;
    const hotUp = new Set();
    (S.events || []).forEach(e => {
      const kind = String(e.kind || (e.payload || {}).kind || "");
      if (kind.startsWith("release.") && now - Number(e.at || (e.payload || {}).at || 0) < 120) {
        hotUp.add(e.factory_ref || (e.payload || {}).factory_ref);
      }
    });
    const hotDown = new Set();
    (S.actions || []).forEach(a => {
      const actor = (a.actor || {}).id || "";
      if (actor === "fleet-flow" && now - Number(a.created_at || 0) < 120) hotDown.add(a.factory_ref);
    });

    const defs = facs.map(f =>
      '<linearGradient id="fg-' + esc(shortRef(f.factory_ref)) + '" x1="0" y1="0" x2="1" y2="1">' +
      '<stop offset="0" stop-color="' + colorFor(f.factory_ref) + '"/><stop offset="1" stop-color="#3f3f46"/></linearGradient>'
    ).join("");

    const parts = [];
    const edgePath = (x1, y1, x2, y2, cls, color, marker, label, arc) => {
      const mx = (x1 + x2) / 2;
      const d = "M " + x1 + " " + y1 + " C " + mx + " " + (y1 + arc) + ", " + mx + " " + (y2 + arc) + ", " + x2 + " " + y2;
      let out = '<path class="edge ' + cls + '"' + (color ? ' stroke="' + color + '"' : "") +
        (marker ? ' marker-end="url(#' + marker + ')"' : "") + ' d="' + d + '"><title>' + esc(label) + "</title></path>";
      if (label && cls.indexOf("push") >= 0) {
        const midY = 0.125 * y1 + 0.375 * (y1 + arc) + 0.375 * (y2 + arc) + 0.125 * y2;
        const w = label.length * 6.6 + 16;
        out += '<rect x="' + (mx - w / 2) + '" y="' + (midY - 26) + '" width="' + w + '" height="18" rx="9" fill="#1f1f23" stroke="#3f3f46"/>' +
          '<text x="' + mx + '" y="' + (midY - 13) + '" fill="#e4e4e7" font-size="11" text-anchor="middle">' + esc(label) + "</text>";
      }
      return out;
    };

    // events up: every factory reports to the manager (thin, unlabelled —
    // the legend says so once; only animation carries news)
    facs.forEach(f => {
      const p = pos[f.factory_ref];
      if (!p) return;
      const fromRight = right.includes(f);
      const hot = hotUp.has(f.factory_ref);
      parts.push(edgePath(
        fromRight ? p[0] - 4 : p[0] + 214, p[1] + 34,
        fromRight ? hub[0] + 214 : hub[0] - 4, hub[1] + 34,
        "up" + (hot ? " hot" : ""), null, null,
        (f.name || shortRef(f.factory_ref)) + " reports events to the Fleet Manager",
        fromRight ? -36 : -16));
    });
    // pushes down: configured peer relationships, labelled by kind
    const KIND = { hands_off_to: ["#c084fc", "arr-purple"], notifies: ["#38bdf8", "arr-blue"] };
    edges.forEach(e => {
      const dst = byShort[String(e.to || "")];
      if (!dst || !pos[dst.factory_ref]) return;
      const kind = String(e.kind || "depends_on");
      const kc = KIND[kind] || ["#6366f1", "arr-indigo"];
      const hot = hotDown.has(dst.factory_ref);
      const p = pos[dst.factory_ref];
      let label = kind;
      if (showDesign) {
        if (e.on) label += " on " + e.on;
        const deploy = Array.isArray(e.deploy) ? e.deploy : (e.deploy ? [e.deploy] : []);
        if (deploy.length) label += " → deploy " + deploy.join("/");
      }
      parts.push(edgePath(hub[0] + 210, hub[1] + 34, p[0] - 4, p[1] + 34,
        "push" + (hot ? " hot" : ""), hot ? "#4ade80" : kc[0], hot ? "arr-green" : kc[1],
        label, 36));
    });
    // designed review relationships: sender parks, receiver grants on their
    // review lane — drawn in Design view so the architecture reads at a glance
    if (showDesign) {
      facs.forEach(f => {
        const rels = ((f.info || {}).relationships) || [];
        rels.forEach(rel => {
          if (String(rel.kind || "") !== "review") return;
          const src = pos[f.factory_ref];
          if (!src) return;
          const peer = String(rel.peer || "");
          const dstNode = peer === "fleet:manager" || peer === "manager" ? null : byShort[peer] || byShort[peer.split(":").pop()];
          const dstPos = dstNode ? pos[dstNode.factory_ref] : null;
          const x2 = dstPos ? dstPos[0] - 4 : hub[0] - 4;
          const y2 = (dstPos ? dstPos[1] : hub[1]) + 34;
          const fromRight = dstPos ? right.includes(dstNode) : true;
          let label = "review";
          if (rel.lane) label += " → " + rel.lane;
          if (rel.on && rel.on !== "done") label += " on " + rel.on;
          const deploy = Array.isArray(rel.deploy) ? rel.deploy : (rel.deploy ? [rel.deploy] : []);
          if (deploy.length) label += " → deploy " + deploy.join("/");
          parts.push(edgePath(
            fromRight ? src[0] - 4 : src[0] + 214, src[1] + 34,
            fromRight ? x2 + 218 : x2, y2,
            "push", "#fbbf24", "arr-amber", label, fromRight ? 36 : -36));
        });
      });
    }

    const node = (f, x, y, isHub) => {
      const st = isHub ? "hub" : (f.stale ? "stale" : ((f.info || {}).running ? "run" : "idle"));
      const stColor = { run: "#4ade80", idle: "#fbbf24", stale: "#f87171", hub: "#22d3ee" }[st];
      const stWord = isHub ? "HEAD OFFICE" : { run: "RUNNING", idle: "IDLE", stale: "STALE" }[st];
      const name = isHub ? "Fleet Manager" : (f.name || f.factory_id || shortRef(f.factory_ref));
      const nTickets = isHub ? 0 : (f.tickets || []).length;
      const sub = isHub
        ? facs.length + " factor" + (facs.length === 1 ? "y" : "ies")
        : (f.execution || "factory") + " · " + nTickets + " ticket" + (nTickets === 1 ? "" : "s");
      const color = isHub ? "#06b6d4" : colorFor(f.factory_ref);
      const grad = isHub ? "fg-hub" : "fg-" + esc(shortRef(f.factory_ref));
      const act = isHub ? "" : " data-act='goto-factory' data-ref='" + esc(f.factory_ref) + "' data-short='" + esc(shortRef(f.factory_ref)) + "'";
      return "<g class='node'" + act + (isHub ? "" : " tabindex='0' role='link' aria-label='" + esc(name) + "'") + ">" +
        "<rect class='body' x='" + x + "' y='" + y + "' width='210' height='68' rx='12' stroke='" + color + "'/>" +
        "<rect x='" + (x + 10) + "' y='" + (y + 12) + "' width='40' height='40' rx='9' fill='url(#" + grad + ")'/>" +
        "<g transform='translate(" + (x + 16) + "," + (y + 16) + ") scale(1.25)' fill='none' stroke='#ffffff' stroke-width='2' stroke-linejoin='round'>" +
        "<path d='M2 20a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V8l-7 5V8l-7 5V4a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2Z'/></g>" +
        "<circle cx='" + (x + 186) + "' cy='" + (y + 18) + "' r='5' fill='" + stColor + "'/>" +
        "<text class='name' x='" + (x + 60) + "' y='" + (y + 28) + "'>" + esc(name) + "</text>" +
        "<text class='status' x='" + (x + 60) + "' y='" + (y + 44) + "' fill='" + stColor + "'>" + stWord + "</text>" +
        "<text class='sub' x='" + (x + 60) + "' y='" + (y + 60) + "'>" + esc(sub) + "</text></g>";
    };

    facs.forEach(f => { const p = pos[f.factory_ref]; if (p) parts.push(node(f, p[0], p[1], false)); });
    parts.push(node(null, hub[0], hub[1], true));

    const vb = "0 0 1150 " + vbH;
    return "<div class='mapwrap'>" +
      "<svg class='graph' id='fleetMap' viewBox='" + vb + "' data-vb='" + esc(vb) + "' role='img' aria-label='Fleet map'>" +
      "<defs><marker id='arr-green' viewBox='0 0 10 10' refX='9' refY='5' markerWidth='7' markerHeight='7' orient='auto-start-reverse'><path d='M0,0 L10,5 L0,10 z' fill='#4ade80'/></marker>" +
      "<marker id='arr-purple' viewBox='0 0 10 10' refX='9' refY='5' markerWidth='7' markerHeight='7' orient='auto-start-reverse'><path d='M0,0 L10,5 L0,10 z' fill='#c084fc'/></marker>" +
      "<marker id='arr-blue' viewBox='0 0 10 10' refX='9' refY='5' markerWidth='7' markerHeight='7' orient='auto-start-reverse'><path d='M0,0 L10,5 L0,10 z' fill='#38bdf8'/></marker>" +
      "<marker id='arr-indigo' viewBox='0 0 10 10' refX='9' refY='5' markerWidth='7' markerHeight='7' orient='auto-start-reverse'><path d='M0,0 L10,5 L0,10 z' fill='#6366f1'/></marker>" +
      "<marker id='arr-amber' viewBox='0 0 10 10' refX='9' refY='5' markerWidth='7' markerHeight='7' orient='auto-start-reverse'><path d='M0,0 L10,5 L0,10 z' fill='#fbbf24'/></marker>" +
      "<linearGradient id='fg-hub' x1='0' y1='0' x2='1' y2='1'><stop offset='0' stop-color='#06b6d4'/><stop offset='1' stop-color='#c084fc'/></linearGradient>" +
      defs + "</defs>" + parts.join("") + "</svg>" +
      "<div class='mapzoom'>" +
      "<button type='button' data-act='zoom-out' title='Zoom out' aria-label='Zoom out'>−</button>" +
      "<button type='button' data-act='zoom-in' title='Zoom in' aria-label='Zoom in'>+</button>" +
      "<button type='button' data-act='zoom-reset' title='Reset view' aria-label='Reset view'>⤢</button>" +
      "</div></div>" +
      "<p class='maplegend'><span class='sw' style='border-color:#4b4e6d;border-top-style:dashed'></span>events up" +
      "<span class='sw' style='border-color:#c084fc'></span>hands-off" +
      "<span class='sw' style='border-color:#38bdf8'></span>notifies" +
      (showDesign ? "<span class='sw' style='border-color:#fbbf24'></span>review (grant releases)" : "") +
      "&nbsp;·&nbsp; animated edge = activity in the last 2 minutes &nbsp;·&nbsp; " +
      "<span style='color:#4ade80'>●</span> running <span style='color:#fbbf24'>●</span> idle <span style='color:#f87171'>●</span> offline</p>";
  }

  function vDesign() {
    const pending = (S.reviews || []).filter(r => r.status === "pending");
    const rows = pending.map(r =>
      "<div class='attrow static'><span class='fbadge' style='background:" + colorFor(r.sender_ref) + "'>" +
      esc(shortRef(r.sender_ref)) + "</span>" +
      "<span class='ttl'>parks <b>" + esc(r.origin_ticket_id) + "</b> awaiting " + esc(shortRef(r.receiver_ref)) +
      " · lane " + esc(r.lane) +
      ((r.deploy || []).length ? " · deploy " + esc(r.deploy.join("/")) : "") + "</span>" +
      "<span class='when'>" + esc(ago(r.created_at)) + "</span></div>").join("");
    return pageHead("Design",
        "The fleet as designed: factories, the manager hub, the configured flow and the declared " +
        "review relationships. A review edge parks a ticket on the sender until the receiver grants " +
        "done on their review lane; deploy tags say where releases travel.") +
      "<div class='card'><h2>Fleet design</h2>" + designCard() + "</div>" +
      "<div class='card'><h2>Awaiting a grant <span class='cnt stagepill'>" + pending.length + "</span></h2>" +
      (rows || "<p class='muted'>No review requests are waiting on a grant.</p>") + "</div>";
  }

  function mapZoomApply() {
    const svg = $("#fleetMap");
    if (!svg) return;
    const base = (svg.dataset.vb || svg.getAttribute("viewBox")).split(" ").map(Number);
    const scale = Math.pow(1.25, ui.mapZoom);
    const w = base[2] / scale, h = base[3] / scale;
    svg.setAttribute("viewBox",
      (base[0] + (base[2] - w) / 2) + " " + (base[1] + (base[3] - h) / 2) + " " + w + " " + h);
  }

  /* ----- Board: every ticket across the fleet ----- */

  function vBoard() {
    const facs = factories();
    if (!facs.length) {
      return pageHead("Board", "Every ticket across the fleet, in one working surface.") +
        "<div class='card'><p class='muted'>No factories yet — add one under " +
        "<a href='/factories' data-nav>Factories</a> → Connections.</p></div>";
    }
    const routeTargets = facs.map(f =>
      "<span class='route-target' data-drop='" + esc(JSON.stringify({ kind: "route", target: f.factory_ref })) +
      "' title='Drop a card here to route it to " + esc(shortRef(f.factory_ref)) + " (" +
      esc(modeShort(f.execution)) + ")'>" +
      "<span class='statedot' style='background:" + colorFor(f.factory_ref) + "'></span>" +
      esc(f.name || shortRef(f.factory_ref)) + "</span>").join("");

    const lanes = LANES.map(l => boardLane(l)).join("");
    return pageHead("Board",
        "Every ticket across the fleet. Drag a card between lanes to move it on its own factory " +
        "(into Queued needs that factory's grant); drop a card on a factory above to route it. " +
        "Click a card for detail and actions.") +
      "<div class='card'>" +
      "<h2><input id='boardSearch' placeholder='Filter tickets…' size='22' value=\"" + esc(ui.search) + "\"> " +
      "<span id='searchCount' class='muted'></span><span class='spacer'></span>" +
      "<label class='muted' style='font-size:12.5px'><input type='checkbox' data-act='toggle-empty'" +
      (ui.showEmpty ? " checked" : "") + "> show empty lanes</label></h2>" +
      "<div class='routeline'><span class='rl-label'>Route to:</span>" + routeTargets + "</div>" +
      "<div class='lanes" + (ui.showEmpty ? "" : " hide-empty") + "'>" + lanes + "</div>" +
      "</div>";
  }

  function boardLane(lane) {
    const cards = [];
    factories().forEach(f => (f.tickets || []).forEach(t => {
      if (ticketLane(t) === lane.key) cards.push({ f, t });
    }));
    const limit = ui.expanded["b:" + lane.key] ? cards.length : 24;
    const shown = cards.slice(0, limit);
    const body = shown.map(c => ticketCard(c.f, c.t)).join("") +
      (cards.length > limit
        ? "<button type='button' class='more' data-act='expand-lane' data-key='b:" + esc(lane.key) + "'>+" +
          (cards.length - limit) + " more…</button>"
        : "");
    const droppable = lane.key === "shipped" ? "" : " data-drop='" + esc(JSON.stringify({ kind: "lane", lane: lane.key })) + "'";
    return "<div class='lane" + (cards.length ? "" : " is-empty") + "'" + droppable + ">" +
      "<div class='lane-h'>" + esc(lane.label) + " <span class='cnt'>" + cards.length + "</span></div>" +
      (body || "<div class='empty-lane'>Nothing here</div>") + "</div>";
  }

  function ticketCard(f, t) {
    const color = colorFor(f.factory_ref);
    const drag = JSON.stringify({ kind: "ticket", factory: f.factory_ref, ticket: String(t.id),
                                  lane: ticketLane(t), backlog: (backlogByTicket()[String(t.id)] || {}).id || "" });
    return "<div class='tcard' draggable='true' data-drag='" + esc(drag) +
      "' data-act='open-ticket' data-kind='ticket' data-factory='" + esc(f.factory_ref) +
      "' data-ticket='" + esc(t.id) + "' style='border-left-color:" + color + "'>" +
      "<div class='ttl'>" + (t.important ? "<span class='star'>★ </span>" : "") + esc(t.title || t.id) + "</div>" +
      "<div class='meta'><span class='fbadge' style='background:" + color + "'>" + esc(shortRef(f.factory_ref)) + "</span>" +
      "<span>" + esc(t.id) + "</span>" +
      (ticketLane(t) === "other" && t.list ? "<span class='modebadge'>" + esc(String(t.list)) + "</span>" : "") +
      ((t.labels || []).length ? "<span>" + esc((t.labels || []).join(", ")) + "</span>" : "") +
      "</div></div>";
  }

  /* ----- Specs & backlog: the manager's own board + the filing queue ----- */

  function vSpecs() {
    return pageHead("Specs &amp; backlog",
        "The Fleet Manager is the system of record for specs and backlog. This board is the manager's own " +
        "work; the filing queue below holds items waiting to go to a factory. Queued onward belongs to the factories.") +
      fmBoard() + filingQueue();
  }

  function fmBoard() {
    const tickets = (S.board || []);
    const lanes = FM_LANES.map(l => {
      const cards = tickets.filter(t => String(t.list || "").toLowerCase() === l.key);
      const body = cards.map(t => {
        const nextIdx = FM_LANES.findIndex(x => x.key === l.key) + 1;
        const next = FM_LANES[nextIdx];
        return "<div class='tcard' draggable='true' data-drag='" + esc(JSON.stringify({ kind: "fm", id: String(t.id), lane: l.key })) +
          "' data-act='open-ticket' data-kind='fm' data-ticket='" + esc(t.id) + "' style='border-left-color:#06b6d4'>" +
          "<div class='ttl'>" + esc(t.title || t.id) + "</div>" +
          "<div class='meta'><span class='modebadge'>" + esc(t.kind || "ticket") + "</span>" +
          ((t.labels || []).length ? "<span>" + esc((t.labels || []).join(", ")) + "</span>" : "") +
          (next ? "<button type='button' class='btn ghost sm' data-act='fm-advance' data-id='" + esc(t.id) +
            "' data-lane='" + esc(next.key) + "'>→ " + esc(next.label) + "</button>" : "") +
          "</div></div>";
      }).join("");
      return "<div class='lane fm-lane" + (cards.length ? "" : " is-empty") + "' data-drop='" +
        esc(JSON.stringify({ kind: "fm-lane", lane: l.key })) + "'><div class='lane-h'>" + esc(l.label) +
        " <span class='cnt'>" + cards.length + "</span></div>" +
        (body || "<div class='empty-lane'>Nothing here</div>") + "</div>";
    }).join("");

    const factoryOptions = factories().map(f =>
      "<option value='" + esc(f.factory_ref) + "'>" + esc(f.name || shortRef(f.factory_ref)) + "</option>").join("");

    return "<div class='card'><h2>Manager board <span class='spacer'></span>" +
      "<small>drag cards between lanes · click a card to edit</small></h2>" +
      "<div class='lanes hide-empty'>" + lanes + "</div>" +
      "<h2 style='margin-top:1.1rem'>New spec or ticket</h2>" +
      "<form data-form='fm-new'>" +
      "<div class='formrow'>" +
      "<div class='field grow2'><span class='lbl'>Title</span><input name='title' placeholder='What needs doing?' required></div>" +
      "<div class='field'><span class='lbl'>Kind</span><select name='kind'><option value='ticket'>Ticket</option><option value='spec'>Spec</option></select></div>" +
      "<div class='field'><span class='lbl'>Lane</span><select name='list'>" +
      FM_LANES.map(l => "<option value='" + l.key + "'" + (l.key === "specs" ? " selected" : "") + ">" + esc(l.label) + "</option>").join("") +
      "</select></div></div>" +
      "<div class='formrow' style='margin-top:.5rem'>" +
      "<div class='field'><span class='lbl'>Labels (comma-separated)</span><input name='labels' placeholder='release, checkout'></div>" +
      "<div class='field grow2'><span class='lbl'>Notes / Done when…</span><textarea name='notes' rows='3' placeholder='Goal, scope, acceptance criteria…'></textarea></div>" +
      "</div>" +
      "<div style='margin-top:.6rem'><button type='submit'>Add to manager board</button></div>" +
      "</form></div>";
  }

  function filingQueue() {
    const items = S.backlog || [];
    const rows = items.map(b => {
      const editing = ui.editingBacklog === b.id;
      if (editing) {
        return "<tr><td colspan='5'><form data-form='backlog-edit' class='inlineform'>" +
          "<input type='hidden' name='id' value='" + esc(b.id) + "'>" +
          "<div class='field grow2'><input name='title' value='" + esc(b.title) + "' placeholder='Title'></div>" +
          "<div class='field grow2'><input name='notes' value='" + esc(b.notes || "") + "' placeholder='Notes'></div>" +
          "<button type='submit' class='btn sm'>Save</button>" +
          "<button type='button' class='btn ghost sm' data-act='cancel-edit-backlog'>Cancel</button>" +
          "</form></td></tr>";
      }
      const f = findFactory(b.factory_ref);
      return "<tr>" +
        "<td>" + esc(b.title) + ((b.notes) ? "<div class='faint' style='font-size:12px'>" + esc(String(b.notes).slice(0, 120)) + "</div>" : "") + "</td>" +
        "<td><span class='fbadge' style='background:" + colorFor(b.factory_ref) + "'>" + esc(shortRef(b.factory_ref)) + "</span></td>" +
        "<td><span class='statuschip " + esc(b.status || "pending") + "'>" + esc(b.status || "pending") + "</span>" +
        (b.ticket_id ? " <a href='#' data-act='open-ticket' data-kind='ticket' data-factory='" + esc(b.factory_ref) +
          "' data-ticket='" + esc(b.ticket_id) + "'>" + esc(b.ticket_id) + "</a>" : "") + "</td>" +
        "<td class='faint'>" + esc(ago(b.created_at)) + "</td>" +
        "<td class='actions'>" +
        "<button type='button' class='btn ghost sm' data-act='edit-backlog' data-id='" + esc(b.id) + "'>Edit</button> " +
        "<button type='button' class='btn ghost sm' data-act='assign-backlog-prompt' data-id='" + esc(b.id) +
        "' data-factory='" + esc(b.factory_ref) + "'>Assign…</button> " +
        "<button type='button' class='btn danger sm' data-act='del-backlog' data-id='" + esc(b.id) + "'>Delete</button>" +
        "</td></tr>";
    }).join("");

    const factoryOptions = factories().map(f =>
      "<option value='" + esc(f.factory_ref) + "'>" + esc(f.name || shortRef(f.factory_ref)) + "</option>").join("");

    return "<div class='card'><h2>Filing queue <span class='spacer'></span>" +
      "<small>items the manager owns, waiting to reach a factory</small></h2>" +
      (items.length
        ? "<table class='data'><tr><th>Item</th><th>Factory</th><th>Status</th><th>Added</th><th></th></tr>" + rows + "</table>"
        : "<p class='muted'>The filing queue is empty.</p>") +
      "<form data-form='backlog-new'>" +
      "<div class='formrow'>" +
      "<div class='field grow2'><span class='lbl'>Title</span><input name='title' placeholder='What should reach which factory?' required></div>" +
      "<div class='field'><span class='lbl'>Factory</span><select name='factory_ref' required>" +
      "<option value='' disabled selected>choose…</option>" + factoryOptions + "</select></div>" +
      "<div class='field'><span class='lbl'>Kind</span><select name='kind'><option value='ticket'>Ticket</option><option value='spec'>Spec</option></select></div>" +
      "</div>" +
      "<div class='formrow' style='margin-top:.5rem'>" +
      "<div class='field grow2'><span class='lbl'>Notes</span><input name='notes' placeholder='Context for the factory team'></div>" +
      "<div class='field'><span class='lbl'>Labels</span><input name='labels' placeholder='comma, separated'></div>" +
      "</div>" +
      "<div style='margin-top:.6rem'><button type='submit'>Add to filing queue</button></div>" +
      "</form></div>";
  }

  /* ----- Releases & epics ----- */

  function vReleases() {
    const epics = S.epics || [];
    const factoryOptions = factories().map(f =>
      "<option value='" + esc(f.factory_ref) + "'>" + esc(f.name || shortRef(f.factory_ref)) + "</option>").join("");
    const epicOptions = epics.map(e =>
      "<option value='" + esc(e.id) + "'>" + esc(e.title) + "</option>").join("");

    const cards = epics.map(ep => {
      const slices = ep.slices || [];
      const gateOpen = slices.length && slices.every(s => ["integrated", "done"].includes(String(s.stage)));
      const sliceRows = slices.map(s => {
        return "<div class='slicerow'><span class='fbadge' style='background:" + colorFor(s.factory_ref) + "'>" +
          esc(shortRef(s.factory_ref)) + "</span>" +
          "<span class='muted'>" + esc(s.version || "unversioned") + (s.lane ? " · lane " + esc(s.lane) : "") + "</span>" +
          "<span class='stagepill stage-" + esc(s.stage) + "'>" + esc(s.stage) + "</span>" +
          "<form data-form='slice-stage' class='inlineform' style='margin:0'>" +
          "<input type='hidden' name='epic_id' value='" + esc(ep.id) + "'>" +
          "<input type='hidden' name='factory_ref' value='" + esc(s.factory_ref) + "'>" +
          "<input type='hidden' name='version' value='" + esc(s.version || "") + "'>" +
          "<input type='hidden' name='lane' value='" + esc(s.lane || "") + "'>" +
          "<select name='stage' class='sm'>" + ["planning", "building", "qa", "integrated", "done"].map(st =>
            "<option value='" + st + "'" + (st === s.stage ? " selected" : "") + ">" + st + "</option>").join("") + "</select>" +
          "<button type='submit' class='btn ghost sm'>Set</button></form></div>";
      }).join("");
      const editing = ui.editingEpic === ep.id;
      const editForm = editing
        ? "<form data-form='epic-edit' style='margin-top:.6rem'>" +
          "<input type='hidden' name='id' value='" + esc(ep.id) + "'>" +
          "<div class='formrow'><div class='field'><span class='lbl'>Title</span><input name='title' value='" + esc(ep.title) + "'></div>" +
          "<div class='field'><span class='lbl'>Release train</span><input name='train' value='" + esc(ep.train || "") + "'></div>" +
          "<div class='field'><span class='lbl'>Status</span><input name='status' value='" + esc(ep.status || "") + "'></div></div>" +
          "<div class='field'><span class='lbl'>Description</span><textarea name='description' rows='2'>" + esc(ep.description || "") + "</textarea></div>" +
          "<div class='field'><span class='lbl'>Done when…</span><textarea name='acceptance' rows='2'>" + esc(ep.acceptance || "") + "</textarea></div>" +
          "<div class='dactions'><button type='submit' class='btn sm'>Save epic</button>" +
          "<button type='button' class='btn ghost sm' data-act='cancel-edit-epic'>Cancel</button></div></form>"
        : "";
      return "<div class='card epic-card'><div class='fhead' style='display:flex;align-items:center;gap:.5rem;flex-wrap:wrap'>" +
        "<b style='color:#f4f4f5;font-size:14.5px'>" + esc(ep.title) + "</b>" +
        (ep.train ? "<span class='modebadge'>train " + esc(ep.train) + "</span>" : "") +
        (ep.status ? "<span class='stagepill'>" + esc(ep.status) + "</span>" : "") +
        "<span class='spacer' style='flex:1'></span>" +
        "<button type='button' class='btn ghost sm' data-act='edit-epic' data-id='" + esc(ep.id) + "'>Edit</button></div>" +
        (ep.description ? "<p class='muted' style='margin:.4rem 0'>" + esc(ep.description) + "</p>" : "") +
        (ep.acceptance ? "<p class='muted' style='margin:.2rem 0'><b>Done when:</b> " + esc(ep.acceptance) + "</p>" : "") +
        (sliceRows || "<p class='muted'>No slices yet.</p>") + editForm +
        "<p style='margin:.5rem 0 0'><span class='gatepill " + (gateOpen ? "gate-open" : "gate-blocked") + "'>" +
        (slices.length ? (gateOpen ? "✓ Ready to commit — every slice is integrated" : "Blocked — slices must pass QA and integrate first")
                       : "No slices yet") + "</span></p></div>";
    }).join("");

    const shapes = (S.lane_shapes || []).map(sh =>
      "<tr><td>" + esc(sh.name) + "</td><td class='muted'>" + esc((sh.lanes || []).join(", ")) + "</td>" +
      "<td class='faint'>" + esc(ago(sh.created_at)) + "</td></tr>").join("");

    return pageHead("Releases &amp; epics",
        "Epics are shared bodies of work; each factory slice walks its own stages (planning → building → QA → integrated). " +
        "A slice reaches the commit gate only when its QA passes.") +
      "<div class='card'><h2>Epics</h2>" +
      (cards || "<p class='muted'>No epics yet.</p>") +
      "<h2 style='margin-top:1rem'>Create an epic</h2>" +
      "<form data-form='epic-new'>" +
      "<div class='formrow'><div class='field grow2'><span class='lbl'>Title</span><input name='title' placeholder='e.g. Checkout payments overhaul' required></div>" +
      "<div class='field'><span class='lbl'>Release train</span><input name='train' placeholder='e.g. 2026.12'></div></div>" +
      "<div class='field'><span class='lbl'>Description</span><textarea name='description' rows='2' placeholder='What this epic is, for whom, and why now…'></textarea></div>" +
      "<div class='field'><span class='lbl'>Done when… (acceptance)</span><textarea name='acceptance' rows='2'></textarea></div>" +
      "<button type='submit'>Create epic</button></form></div>" +
      "<div class='card'><h2>Add a slice</h2>" +
      "<form data-form='slice-new'>" +
      "<div class='formrow'>" +
      "<div class='field grow2'><span class='lbl'>Epic</span><select name='epic_id' required>" +
      (epicOptions || "<option value='' disabled selected>create an epic first</option>") + "</select></div>" +
      "<div class='field'><span class='lbl'>Factory</span><select name='factory_ref' required>" +
      "<option value='' disabled selected>choose…</option>" + factoryOptions + "</select></div>" +
      "<div class='field'><span class='lbl'>Version</span><input name='version' placeholder='e.g. 2.0'></div>" +
      "<div class='field'><span class='lbl'>Lane</span><input name='lane' placeholder='e.g. 2026.12'></div></div>" +
      "<div style='margin-top:.6rem'><button type='submit'>Add slice</button></div></form></div>" +
      "<div class='card'><h2>Lane shapes <span class='spacer'></span><small>named lane presets you can roll out to factories</small></h2>" +
      (shapes ? "<table class='data'><tr><th>Shape</th><th>Lanes</th><th>Saved</th></tr>" + shapes + "</table>"
              : "<p class='muted'>No lane shapes saved.</p>") +
      "<form data-form='shape-new' class='formrow' style='margin-top:.5rem'>" +
      "<div class='field'><span class='lbl'>Shape name</span><input name='name' required></div>" +
      "<div class='field grow2'><span class='lbl'>Lanes (comma-separated)</span><input name='lanes' placeholder='e.g. 2026.12, QA' required></div>" +
      "<div class='field' style='flex:0'><button type='submit' style='margin-top:1.1rem'>Save shape</button></div>" +
      "</form></div>";
  }

  /* ----- Factories + connections ----- */

  function vFactories() {
    const facs = factories();
    const cards = facs.map(f => {
      const st = f.stale ? "stale" : ((f.info || {}).running ? "run" : "idle");
      const stWord = { run: "Running", idle: "Idle", stale: "Offline" }[st];
      const color = colorFor(f.factory_ref);
      const base = String((f.info || {}).board_url || f.base_url || "").replace(/\/$/, "");
      const byLane = {};
      (f.tickets || []).forEach(t => {
        const l = rawLane(t);
        (byLane[l] = byLane[l] || []).push(t);
      });
      // The factory's REAL lanes: canonical lifecycle first, then whatever
      // else this board carries (provider lanes, custom lists, release
      // lanes from lane shapes — including the configured-but-empty ones,
      // which ride the descriptor's lanes list) — so GitHub/Jira/release
      // work is visible even before anything sits in it.
      const infoLanes = Array.isArray((f.info || {}).lanes) ? f.info.lanes.map(String) : [];
      const extras = [];
      const pushLane = (k) => {
        const key = String(k || "").toLowerCase();
        if (key && !extras.includes(key) && !LANES.some(l => l.key === key)) extras.push(key);
      };
      Object.keys(byLane).sort().forEach(pushLane);
      infoLanes.forEach(pushLane);
      const strip = LANES.map(l => l.key).concat(extras).map(key => {
        const list = byLane[key] || [];
        const canonical = LANES.some(l => l.key === key);
        const label = (LANES.find(l => l.key === key) || {}).label || key;
        const shown = ui.expanded["f:" + f.factory_ref + ":" + key] ? list : list.slice(0, 3);
        const chips = shown.map(t =>
          "<a class='tcard' href='#' data-act='open-ticket' data-kind='ticket' data-factory='" + esc(f.factory_ref) +
          "' data-ticket='" + esc(t.id) + "' data-nodrag='1' style='border-left-color:" + color +
          ";display:block;text-decoration:none;cursor:pointer'>" +
          (t.important ? "<span class='star'>★ </span>" : "") + esc(t.title || t.id) + "</a>").join("");
        const more = list.length > shown.length
          ? "<button type='button' class='more' data-act='expand-lane' data-key='f:" + esc(f.factory_ref) + ":" + esc(key) + "'>+" +
            (list.length - shown.length) + " more…</button>" : "";
        return "<div class='lane" + (list.length ? "" : (canonical ? " is-empty" : "")) + "'><div class='lane-h'>" + esc(label) +
          " <span class='cnt'>" + list.length + "</span></div>" + (chips + more || "<div class='empty-lane'>—</div>") + "</div>";
      }).join("");
      const preview = base
        ? "<details class='preview'><summary>Factory board preview</summary>" +
          ((f.info || {}).auth_required ? "<p class='muted' style='font-size:12px'>Opens the board login — the preview can't sign in for you.</p>" : "") +
          "<iframe class='board' src='" + esc(base) + "' title='" + esc(f.factory_ref) + " board' loading='lazy'></iframe></details>"
        : "";
      return "<div class='card factory-card' id='factory-" + esc(shortRef(f.factory_ref)) + "' style='border-left-color:" + color + "'>" +
        "<div class='fhead'><span class='statedot st-" + (st === "run" ? "run" : st === "idle" ? "idle" : "stale") + "'></span>" +
        "<span class='fname'>" + esc(f.name || f.factory_id || shortRef(f.factory_ref)) + "</span>" +
        "<span class='fref'>" + esc(f.factory_ref) + "</span>" +
        (f.execution ? "<span class='modebadge'>" + esc(f.execution) + "</span>" : "") +
        "<span class='fstat " + (st === "stale" ? "bad" : "muted") + "'>" + stWord +
        (f.last_seen_at ? " · seen " + esc(ago(f.last_seen_at)) : "") + "</span>" +
        "<span class='spacer'></span>" +
        "<a class='openbtn' href='/messages?factory=" + esc(f.factory_ref) + "' data-nav>Message</a> " +
        (base ? "<a class='openbtn' href='" + esc(base) + "' target='_blank' rel='noopener'>Open board ↗</a>" : "") +
        "</div><div class='lanes hide-empty'>" + strip + "</div>" + preview + "</div>";
    }).join("");

    const serverRows = facs.map(f =>
      "<tr><td><span class='fbadge' style='background:" + colorFor(f.factory_ref) + "'>" + esc(shortRef(f.factory_ref)) + "</span> " +
      "<span class='faint'>" + esc(f.factory_ref) + "</span></td>" +
      "<td class='muted'>" + esc(f.base_url || "") + "</td>" +
      "<td>" + esc(f.execution || "—") + "</td>" +
      "<td class='muted'>" + esc(f.key_id || "—") + "</td>" +
      "<td class='faint'>" + esc(f.enabled ? "enabled" : "disabled") + "</td>" +
      "<td class='faint'>" + esc(ago(f.last_seen_at)) + "</td>" +
      "<td class='actions'>" +
      (f.enabled
        ? "<button type='button' class='btn ghost sm' data-act='disable-factory' data-ref='" + esc(f.factory_ref) + "'>Disable</button> "
        : "<button type='button' class='btn ghost sm' data-act='enable-factory' data-ref='" + esc(f.factory_ref) + "'>Enable</button> ") +
      "<button type='button' class='btn danger sm' data-act='remove-factory' data-ref='" + esc(f.factory_ref) + "'>Remove</button>" +
      "</td></tr>").join("");

    return pageHead("Factories", "Every factory in the fleet: its lanes at a glance, and the connections that bind it to the manager.") +
      (cards || "<div class='card'><p class='muted'>No factories yet — connect one below, or issue it a key under " +
        "<a href='/keys' data-nav>Keys</a> and point its config panel at this manager.</p></div>") +
      "<div class='card' id='servers'><h2>Connections</h2>" +
      "<form data-form='server-new' class='formrow' style='margin-bottom:.8rem'>" +
      "<div class='field grow2'><span class='lbl'>Manager URL of the factory server</span><input name='url' placeholder='https://factory.example:8000' required></div>" +
      "<div class='field'><span class='lbl'>Factory key (optional)</span><input name='token' type='password' placeholder='issued under Keys'></div>" +
      "<div class='field'><span class='lbl'>Board URL (optional)</span><input name='board_url' placeholder='EServer editor URL'></div>" +
      "<div class='field' style='flex:0'><button type='submit' style='margin-top:1.1rem'>Add &amp; probe</button></div>" +
      "</form>" +
      (facs.length
        ? "<table class='data'><tr><th>Factory</th><th>URL</th><th>Mode</th><th>Key</th><th>State</th><th>Last seen</th><th></th></tr>" +
          serverRows + "</table>"
        : "<p class='muted'>No connections yet.</p>") +
      "</div>";
  }

  /* ----- Messages ----- */

  function vMessages() {
    const msgs = (S.messages || []).slice().reverse();
    const list = msgs.map(m => {
      return "<div class='msgrow'><div class='mhead'><b>" + esc(m.author || "manager") + "</b>" +
        "<span class='fbadge' style='background:" + colorFor(m.factory_ref) + "'>" + esc(shortRef(m.factory_ref)) + "</span>" +
        (m.ticket_id ? "<a href='#' data-act='open-ticket' data-kind='ticket' data-factory='" + esc(m.factory_ref) +
          "' data-ticket='" + esc(m.ticket_id) + "'>" + esc(m.ticket_id) + "</a>" : "") +
        "<span>" + esc(ago(m.at)) + "</span></div>" +
        "<div>" + esc(m.text) + "</div></div>";
    }).join("");

    const factoryOptions = factories().map(f =>
      "<option value='" + esc(f.factory_ref) + "'" + (ui.msgFactory === f.factory_ref ? " selected" : "") + ">" +
      esc(f.name || shortRef(f.factory_ref)) + "</option>").join("");

    return pageHead("Messages", "Speak to manned factory teams. Messages ride the manager hub — the factory picks them up on its next contact.") +
      "<div class='card'><h2>Write a message</h2>" +
      "<form data-form='message-new'>" +
      "<div class='formrow'>" +
      "<div class='field'><span class='lbl'>To factory</span><select name='factory_ref' id='msgFactory' required>" +
      "<option value='' disabled" + (factoryOptions ? "" : " selected") + ">choose…</option>" + factoryOptions + "</select></div>" +
      "<div class='field'><span class='lbl'>About ticket (optional)</span><select name='ticket_id' id='msgTicket'><option value=''>— none —</option></select></div>" +
      "</div>" +
      "<div class='field' style='margin-top:.5rem'><span class='lbl'>Message</span><textarea name='text' rows='3' placeholder='What does the team need to know?' required></textarea></div>" +
      "<button type='submit'>Post message</button></form></div>" +
      "<div class='card'><h2>Recent messages</h2>" +
      (list || "<p class='muted'>No messages yet.</p>") + "</div>";
  }

  /* ----- Activity ----- */

  function vActivity() {
    const events = (S.events || []).slice();
    const rows = events.map(e => {
      const ref = e.factory_ref || (e.payload || {}).factory_ref || "?";
      const kind = e.kind || (e.payload || {}).kind || "?";
      const tid = e.ticket_id || (e.payload || {}).ticket_id || "";
      return "<div class='actrow' data-f='" + esc(ref) + "' data-k='" + esc(String(kind).toLowerCase()) + "'>" +
        "<span class='when' style='margin:0;min-width:70px'>" + esc(ago(e.at)) + "</span>" +
        "<span class='fbadge' style='background:" + colorFor(ref) + "'>" + esc(shortRef(ref)) + "</span>" +
        "<span>" + esc(kind) + "</span>" +
        (tid ? "<a href='#' data-act='open-ticket' data-kind='ticket' data-factory='" + esc(ref) +
          "' data-ticket='" + esc(tid) + "'>" + esc(tid) + "</a>" : "") +
        "</div>";
    }).join("");

    const factoryOptions = factories().map(f =>
      "<option value='" + esc(f.factory_ref) + "'>" + esc(f.name || shortRef(f.factory_ref)) + "</option>").join("");

    return pageHead("Activity", "The event feed: everything factories have reported, newest first.") +
      "<div class='card'><h2>" +
      "<select id='actFactory'><option value=''>All factories</option>" + factoryOptions + "</select> " +
      "<input id='actSearch' placeholder='Filter by kind…' size='18'> " +
      "<span id='actCount' class='muted'></span></h2>" +
      (rows || "<p class='muted'>No events yet.</p>") + "</div>";
  }

  function applyActivityFilter() {
    const sel = $("#actFactory"), q = $("#actSearch");
    if (!sel || !q) return;
    const fv = sel.value, query = q.value.toLowerCase();
    let shown = 0;
    $$("#app .actrow").forEach(r => {
      const hit = (!fv || r.dataset.f === fv) && (!query || r.dataset.k.includes(query));
      r.style.display = hit ? "" : "none";
      if (hit) shown++;
    });
    const cnt = $("#actCount");
    if (cnt) cnt.textContent = shown + " event" + (shown === 1 ? "" : "s");
  }

  /* ----- Keys ----- */

  const SCOPES = [
    ["events:write", "report events up to the manager"],
    ["tickets:read", "read the factory's own tickets"],
    ["inbox:receive", "accept hands-off filings into Backlog"],
    ["ticket.flag", "let the manager flag tickets"],
    ["ticket.reorder", "let the manager reorder tickets"],
    ["ticket.move", "let the manager move tickets between lanes (Queued still needs ticket.queue)"],
    ["ticket.comment", "let the manager comment on tickets"],
    ["ticket.queue", "let the manager move work into Queued (off by default)"],
  ];

  function vKeys() {
    const keys = (S.keys || []).map(k => {
      const scopes = Array.isArray(k.scopes) ? k.scopes : [];
      return "<tr><td class='muted'>" + esc(String(k.key_id).slice(0, 12)) + "…</td>" +
        "<td>" + esc(k.factory_id || "—") + (k.label ? " <span class='faint'>(" + esc(k.label) + ")</span>" : "") + "</td>" +
        "<td>" + (k.bound_ref ? "<span class='fbadge' style='background:" + colorFor(k.bound_ref) + "'>" + esc(shortRef(k.bound_ref)) + "</span>" : "<span class='faint'>unbound</span>") + "</td>" +
        "<td class='muted' title='" + esc(scopes.join(", ")) + "'>" + scopes.length + " scope" + (scopes.length === 1 ? "" : "s") + "</td>" +
        "<td>" + (k.enabled ? "<span class='ok'>enabled</span>" : "<span class='faint'>revoked</span>") + "</td>" +
        "<td class='faint'>" + esc(ago(k.last_used_at || k.created_at)) + "</td>" +
        "<td class='actions'>" + (k.enabled
          ? "<button type='button' class='btn danger sm' data-act='revoke-key' data-id='" + esc(k.key_id) + "'>Revoke</button>" : "") +
        "</td></tr>";
    }).join("");

    const factoryIds = Array.from(new Set(factories().map(f => f.factory_id || shortRef(f.factory_ref)))).join(",");

    return pageHead("Keys", "One issued key per factory, used in both directions: the factory reports up with it, and the manager acts down on that factory only.") +
      "<div class='card'><h2>Issue a key</h2>" +
      "<form data-form='key-new'>" +
      "<div class='formrow'>" +
      "<div class='field'><span class='lbl'>Factory ID</span><input name='factory_id' list='knownFactoryIds' placeholder='e.g. backend' required>" +
      "<datalist id='knownFactoryIds'>" + factoryIds.split(",").filter(Boolean).map(x => "<option value='" + esc(x.trim()) + "'>").join("") + "</datalist></div>" +
      "<div class='field grow2'><span class='lbl'>Label (optional)</span><input name='label' placeholder='e.g. laptop of the iOS team'></div>" +
      "</div>" +
      "<div class='lbl' style='font-size:12px;color:var(--muted);margin-top:.4rem'>Scopes</div>" +
      "<div class='scopegrid'>" + SCOPES.map(s =>
        "<label title='" + esc(s[1]) + "'><input type='checkbox' name='scope' value='" + esc(s[0]) + "'" +
        (["events:write", "tickets:read", "inbox:receive", "ticket.move"].includes(s[0]) ? " checked" : "") + "> " + esc(s[0]) + "</label>").join("") +
      "</div>" +
      "<button type='submit'>Issue key</button></form>" +
      "<div id='issuedKey'></div></div>" +
      "<div class='card'><h2>Issued keys</h2>" +
      ((S.keys || []).length
        ? "<table class='data'><tr><th>Key</th><th>Factory</th><th>Bound to</th><th>Scopes</th><th>State</th><th>Last used</th><th></th></tr>" +
          keys + "</table>"
        : "<p class='muted'>No keys issued yet.</p>") + "</div>";
  }

  /* ---------- drawer ---------------------------------------------------------- */

  function openDrawer(kind, key) {
    ui.drawer = { kind, key };
    drawDrawer();
  }

  function closeDrawer() {
    ui.drawer = null;
    drawDrawer();
  }

  function drawDrawer() {
    const host = $("#drawer-root");
    if (!host) return;
    if (!ui.drawer || !S) { host.innerHTML = ""; return; }
    let inner = "";
    if (ui.drawer.kind === "ticket") {
      const parts = String(ui.drawer.key).split("|");
      const t = findTicket(parts[0], parts[1]);
      if (!t) { ui.drawer = null; drawDrawer(); return; }
      inner = ticketDrawer(parts[0], t);
    } else {
      const t = findFm(ui.drawer.key);
      if (!t) { ui.drawer = null; drawDrawer(); return; }
      inner = fmDrawer(t);
    }
    host.innerHTML = "<div class='drawer-backdrop' data-act='close-drawer'></div>" +
      "<aside class='drawer' role='dialog' aria-modal='false'>" + inner + "</aside>";
  }

  function ticketDrawer(ref, t) {
    const f = findFactory(ref);
    const color = colorFor(ref);
    const base = String(((f || {}).info || {}).board_url || (f || {}).base_url || "").replace(/\/$/, "");
    const lane = ticketLane(t);
    const b = backlogByTicket()[String(t.id)];
    const trail = (t.trail || []).map(r =>
      "<div><span class='when'>" + esc(ago(r.at)) + "</span> " +
      esc(r.station || r.event || r.action || "") + (r.text || r.summary || r.reason ? " — " + esc(r.text || r.summary || r.reason) : "") +
      "</div>").join("");
    const laneOptions = LANES.filter(l => l.key !== "shipped" && l.key !== "other").map(l =>
      "<option value='" + l.key + "'" + (l.key === lane ? " selected" : "") + ">" + esc(l.label) + "</option>").join("");
    const realLane = rawLane(t);
    const realOption = LANES.some(l => l.key === realLane) ? "" :
      "<option value='" + esc(realLane) + "'" + (realLane === lane ? " selected" : "") + ">" + esc(realLane) + " (this board)</option>";
    const laneOptionsAll = laneOptions + realOption;
    const routeOptions = factories().filter(x => x.factory_ref !== ref).map(x =>
      "<option value='" + esc(x.factory_ref) + "'>" + esc(x.name || shortRef(x.factory_ref)) + "</option>").join("");

    return "<div class='dhead'><h3>" + (t.important ? "<span class='star'>★</span> " : "") + esc(t.title || t.id) + "</h3>" +
      "<button type='button' class='dclose' data-act='close-drawer' aria-label='Close'>×</button></div>" +
      "<div class='dmeta'><span class='fbadge' style='background:" + color + "'>" + esc(shortRef(ref)) + "</span>" +
      "<span>" + esc(t.id) + "</span><span class='modebadge'>" + esc(lane) + "</span>" +
      (f && f.stale ? "<span class='bad'>factory offline</span>" : "") + "</div>" +
      modeHint((f || {}).execution) +

      "<div class='dsec'><div class='lbl'>Title</div>" +
      "<form data-form='drawer-update' data-factory='" + esc(ref) + "' data-ticket='" + esc(t.id) + "'>" +
      "<input type='hidden' name='ticket_id' value='" + esc(t.id) + "'>" +
      "<input class='edit-title' name='title' value='" + esc(t.title || "") + "'>" +
      "<div class='lbl' style='margin-top:.5rem'>Notes / Done when…</div>" +
      "<textarea class='edit-notes' name='notes' rows='4'>" + esc(t.notes || "") + "</textarea>" +
      "<div class='dactions'><button type='submit' class='btn sm'>Save changes</button></div></form></div>" +

      "<div class='dsec'><div class='lbl'>Move</div>" +
      "<form data-form='drawer-move' class='inlineform'>" +
      "<input type='hidden' name='factory_ref' value='" + esc(ref) + "'>" +
      "<input type='hidden' name='ticket_id' value='" + esc(t.id) + "'>" +
      "<select name='lane'>" + laneOptionsAll + "</select>" +
      "<button type='submit' class='btn ghost sm'>Move…</button>" +
      "<button type='button' class='btn ghost sm' data-act='drawer-pin' data-factory='" + esc(ref) +
      "' data-ticket='" + esc(t.id) + "'>Pin to top</button>" +
      "<button type='button' class='btn ghost sm' data-act='drawer-flag' data-factory='" + esc(ref) +
      "' data-ticket='" + esc(t.id) + "' data-important='" + (t.important ? "true" : "false") + "'>" +
      (t.important ? "Unflag" : "★ Flag") + "</button>" +
      (lane === "queued" ? "" :
        "<button type='button' class='btn ghost sm' data-act='drawer-queue' data-factory='" + esc(ref) +
        "' data-ticket='" + esc(t.id) + "'>Move to Queued</button>") +
      "</form></div>" +

      (routeOptions ? "<div class='dsec'><div class='lbl'>Route to another factory</div>" +
        "<form data-form='drawer-route' class='inlineform'>" +
        "<input type='hidden' name='from_factory' value='" + esc(ref) + "'>" +
        "<input type='hidden' name='ticket_id' value='" + esc(t.id) + "'>" +
        (b ? "<input type='hidden' name='backlog_id' value='" + esc(b.id) + "'>" : "") +
        "<select name='target' required>" + routeOptions + "</select>" +
        "<button type='submit' class='btn ghost sm'>" + (b ? "Reassign" : "Propose handoff") + "</button>" +
        "</form></div>" : "") +

      "<div class='dsec'><div class='lbl'>Comment</div>" +
      "<form data-form='drawer-comment'>" +
      "<input type='hidden' name='factory_ref' value='" + esc(ref) + "'>" +
      "<input type='hidden' name='ticket_id' value='" + esc(t.id) + "'>" +
      "<textarea name='text' rows='2' placeholder='Leave a note for the team…' required></textarea>" +
      "<div class='dactions'><button type='submit' class='btn ghost sm'>Post comment</button></div></form></div>" +

      (trail ? "<div class='dsec'><div class='lbl'>History</div><div class='trail'>" + trail + "</div></div>" : "") +
      (base ? "<div class='dsec'><a class='openbtn' href='" + esc(base) + "/?selected=" + encodeURIComponent(t.id) +
        "' target='_blank' rel='noopener'>Open on factory board ↗</a></div>" : "");
  }

  function fmDrawer(t) {
    const lane = String(t.list || "").toLowerCase();
    const laneOptions = FM_LANES.map(l =>
      "<option value='" + l.key + "'" + (l.key === lane ? " selected" : "") + ">" + esc(l.label) + "</option>").join("");
    const trail = (t.trail || []).map(r =>
      "<div><span class='when'>" + esc(ago(r.at)) + "</span> " +
      esc(r.station || r.event || r.action || "") + (r.text || r.summary ? " — " + esc(r.text || r.summary) : "") + "</div>").join("");
    return "<div class='dhead'><h3>" + esc(t.title || t.id) + "</h3>" +
      "<button type='button' class='dclose' data-act='close-drawer' aria-label='Close'>×</button></div>" +
      "<div class='dmeta'><span class='modebadge'>" + esc(t.kind || "ticket") + "</span><span>" + esc(lane) + "</span>" +
      ((t.labels || []).length ? "<span class='faint'>" + esc((t.labels || []).join(", ")) + "</span>" : "") + "</div>" +
      "<div class='dsec'><form data-form='fm-update' data-id='" + esc(t.id) + "'>" +
      "<div class='lbl'>Title</div><input class='edit-title' name='title' value='" + esc(t.title || "") + "'>" +
      "<div class='lbl' style='margin-top:.5rem'>Notes / Done when…</div>" +
      "<textarea class='edit-notes' name='notes' rows='4'>" + esc(t.notes || "") + "</textarea>" +
      "<div class='dactions'><button type='submit' class='btn sm'>Save changes</button></div></form></div>" +
      "<div class='dsec'><div class='lbl'>Move</div><form data-form='fm-move' class='inlineform'>" +
      "<input type='hidden' name='id' value='" + esc(t.id) + "'>" +
      "<select name='lane'>" + laneOptions + "</select>" +
      "<button type='submit' class='btn ghost sm'>Move…</button></form></div>" +
      (trail ? "<div class='dsec'><div class='lbl'>History</div><div class='trail'>" + trail + "</div></div>" : "");
  }

  /* ---------- actions on tickets ------------------------------------------------ */

  async function sendAction(factoryRef, ticketId, kind, payload, okMsg) {
    return mutate(() => api("POST", "/api/fleet/actions",
      { factory_ref: factoryRef, ticket_id: ticketId, kind, payload: payload || {} }), okMsg);
  }

  async function routeTicket(fromRef, ticketId, target, backlogId, title) {
    if (BAKED) { toast("This is a read-only preview.", "info"); return null; }
    if (backlogId) {
      return mutate(() => api("POST", "/api/fleet/backlog/" + encodeURIComponent(backlogId) + "/assign",
        { factory_ref: target }), "Reassigned to " + shortRef(target));
    }
    const ok = await confirmDlg({
      title: "Propose handoff?",
      body: "This files “" + (title || ticketId) + "” into " + shortRef(target) +
        "'s backlog and comments on the original ticket. Nothing moves until that factory's team accepts it.",
      confirmLabel: "Propose handoff",
    });
    if (!ok) return null;
    return mutate(async () => {
      await api("POST", "/api/fleet/backlog", {
        factory_ref: target,
        title: (title || ticketId) + " (from " + shortRef(fromRef) + ")",
        notes: "Handoff proposed from " + fromRef + " ticket " + ticketId,
      });
      return api("POST", "/api/fleet/actions", {
        factory_ref: fromRef, ticket_id: ticketId, kind: "ticket.comment",
        payload: { text: "Handoff proposed to " + target + " via the Fleet Manager board" },
      });
    }, "Handoff proposed to " + shortRef(target));
  }

  /* ---------- event wiring -------------------------------------------------------- */

  function onClick(e) {
    const nav = e.target.closest("[data-nav]");
    if (nav && nav.tagName === "A" && nav.getAttribute("href").startsWith("/")) {
      e.preventDefault();
      navigate(nav.getAttribute("href"));
      return;
    }
    const node = e.target.closest("[data-act]");
    if (!node) return;
    const act = node.dataset.act;
    const d = node.dataset;

    if (act === "open-ticket") {
      e.preventDefault();
      if (e.target.closest("button") && !d.ticket) return; // let inner buttons work
      openDrawer(d.kind || "ticket", d.kind === "fm" ? d.ticket : d.factory + "|" + d.ticket);
      return;
    }
    switch (act) {
      case "close-drawer": closeDrawer(); break;
      case "sync": doSync(node); break;
      case "goto-factory":
        navigate("/factories");
        setTimeout(() => {
          const el = document.getElementById("factory-" + (d.short || shortRef(d.ref)));
          if (el) el.scrollIntoView({ behavior: "smooth", block: "center" });
        }, 30);
        break;
      case "expand-lane":
        ui.expanded[d.key] = true;
        render();
        break;
      case "zoom-in": ui.mapZoom = Math.min(8, ui.mapZoom + 1); mapZoomApply(); break;
      case "zoom-out": ui.mapZoom = Math.max(-3, ui.mapZoom - 1); mapZoomApply(); break;
      case "zoom-reset": ui.mapZoom = 0; mapZoomApply(); break;
      case "drawer-flag":
        sendAction(d.factory, d.ticket, "ticket.flag",
          { important: d.important !== "true", pin_to_top: true },
          d.important === "true" ? "Unflagged" : "Flagged");
        break;
      case "drawer-queue":
        sendAction(d.factory, d.ticket, "ticket.move", MOVE.queued, "Moved to Queued");
        break;
      case "drawer-pin":
        sendAction(d.factory, d.ticket, "ticket.reorder", { pin_to_top: true }, "Pinned to the top of its lane");
        break;
      case "fm-advance": {
        e.stopPropagation();
        mutate(() => api("POST", "/api/fleet/board/" + encodeURIComponent(d.id) + "/move",
          { to_list: d.lane, to_state: fmLaneState(d.lane) }));
        break;
      }
      case "revoke-key":
        confirmDlg({
          title: "Revoke this key?",
          body: "The factory using it will no longer be able to report or receive actions.",
          confirmLabel: "Revoke", danger: true,
        }).then(ok => {
          if (ok) mutate(() => api("POST", "/api/fleet/keys/" + encodeURIComponent(d.id) + "/revoke", {}), "Key revoked");
        });
        break;
      case "disable-factory":
        mutate(() => api("POST", "/api/fleet/servers/" + encodeURIComponent(d.ref) + "/disable", {}), "Factory disabled");
        break;
      case "enable-factory":
        // enable goes through register again only via servers; use disable toggle endpoint absence:
        mutate(() => api("POST", "/api/fleet/servers/" + encodeURIComponent(d.ref) + "/enable", {}), "Factory enabled");
        break;
      case "remove-factory":
        confirmDlg({
          title: "Remove " + shortRef(d.ref) + "?",
          body: "The factory stops syncing and its keys are unbound. History stays in the store.",
          confirmLabel: "Remove", danger: true,
        }).then(ok => {
          if (ok) mutate(() => api("POST", "/api/fleet/servers/" + encodeURIComponent(d.ref) + "/remove", {}), "Factory removed");
        });
        break;
      case "del-backlog":
        confirmDlg({
          title: "Delete this filing-queue item?",
          body: "It never reached a factory, so nothing downstream changes.",
          confirmLabel: "Delete", danger: true,
        }).then(ok => {
          if (ok) mutate(() => api("POST", "/api/fleet/backlog/" + encodeURIComponent(d.id) + "/delete", {}), "Deleted");
        });
        break;
      case "edit-backlog": ui.editingBacklog = d.id; render(); break;
      case "cancel-edit-backlog": ui.editingBacklog = null; render(); break;
      case "assign-backlog-prompt": {
        const options = factories().map(f =>
          "<option value='" + esc(f.factory_ref) + "'" + (f.factory_ref === d.factory ? " selected" : "") + ">" +
          esc(f.name || shortRef(f.factory_ref)) + "</option>").join("");
        const back = document.createElement("div");
        back.className = "modal-backdrop";
        back.innerHTML = "<div class='modal'><h3>Assign to a factory</h3>" +
          "<p>Cross-factory filings land in the target's Backlog — never silently in Queued.</p>" +
          "<div class='field'><select id='assignSel'>" + options + "</select></div>" +
          "<div class='mactions'><button type='button' class='btn ghost' data-no>Cancel</button>" +
          "<button type='button' class='btn' data-yes>Assign</button></div></div>";
        const done = v => { back.remove(); resolveAssign(v); };
        let resolveAssign = () => {};
        const promise = new Promise(res => { resolveAssign = res; });
        back.addEventListener("click", ev => { if (ev.target === back) done(null); });
        back.querySelector("[data-no]").onclick = () => done(null);
        back.querySelector("[data-yes]").onclick = () => done($("#assignSel", back).value);
        document.body.appendChild(back);
        promise.then(target => {
          if (target) mutate(() => api("POST", "/api/fleet/backlog/" + encodeURIComponent(d.id) + "/assign",
            { factory_ref: target }), "Assigned to " + shortRef(target));
        });
        break;
      }
      case "edit-epic": ui.editingEpic = ui.editingEpic === d.id ? null : d.id; render(); break;
      case "cancel-edit-epic": ui.editingEpic = null; render(); break;
      default: break;
    }
  }

  async function doSync(btn) {
    if (BAKED) { toast("This is a read-only preview.", "info"); return; }
    btn.disabled = true;
    try {
      const s = await api("POST", "/api/fleet/sync", {});
      await refresh();
      const unreach = (s.unreachable || []).length;
      toast("Synced " + s.factories + " factories · " + s.events + " events · " + s.actions_applied +
            " actions applied" + (unreach ? " · unreachable: " + s.unreachable.map(shortRef).join(", ") : ""),
            unreach ? "info" : "ok");
    } catch (e) {
      toast(e.message || String(e), "error");
    } finally {
      btn.disabled = false;
    }
  }

  function onSubmit(e) {
    const form = e.target.closest("form[data-form]");
    if (!form) return;
    e.preventDefault();
    const f = new FormData(form);
    const get = k => String(f.get(k) || "");
    const kind = form.dataset.form;

    if (kind === "server-new") {
      mutate(() => api("POST", "/api/fleet/servers", {
        url: get("url"), token: get("token") || undefined, board_url: get("board_url") || undefined,
      }), "Factory connected").then(r => { if (r) form.reset(); });
      return;
    }
    if (kind === "key-new") {
      mutate(() => api("POST", "/api/fleet/keys", {
        factory_id: get("factory_id"), label: get("label"), scopes: f.getAll("scope"),
      })).then(r => {
        if (!r || !r.token) return;
        form.reset();
        const host = $("#issuedKey");
        if (host) host.innerHTML = "<div class='lbl' style='font-size:12px;color:var(--muted);margin:.6rem 0 .3rem'>" +
          "Key issued — shown once. Give it to the factory operator for its config panel:</div>" +
          "<pre class='keyout'>" + esc(r.token) + "</pre>" +
          "<button type='button' class='btn ghost sm' data-act='copy-key'>Copy</button>";
        host.querySelector("[data-act='copy-key']").onclick = () => {
          if (navigator.clipboard) navigator.clipboard.writeText(r.token).then(() => toast("Copied", "ok"));
          else toast("Copy failed — select the text manually", "error");
        };
      });
      return;
    }
    if (kind === "backlog-new") {
      mutate(() => api("POST", "/api/fleet/backlog", {
        factory_ref: get("factory_ref"), title: get("title"), notes: get("notes"),
        kind: get("kind") || "ticket",
        labels: get("labels").split(",").map(x => x.trim()).filter(Boolean),
      }), "Added to the filing queue").then(r => { if (r) { form.reset(); ui.editingBacklog = null; render(); } });
      return;
    }
    if (kind === "backlog-edit") {
      mutate(() => api("POST", "/api/fleet/backlog/" + encodeURIComponent(get("id")) + "/update",
        { title: get("title"), notes: get("notes") }), "Saved").then(r => {
        if (r) { ui.editingBacklog = null; render(); }
      });
      return;
    }
    if (kind === "message-new") {
      mutate(() => api("POST", "/api/fleet/messages", {
        factory_ref: get("factory_ref"), ticket_id: get("ticket_id"), text: get("text"),
      }), "Message posted").then(r => { if (r) form.reset(); });
      return;
    }
    if (kind === "fm-new") {
      mutate(() => api("POST", "/api/fleet/board/tickets", {
        title: get("title"), kind: get("kind") || "ticket", list: get("list") || "specs",
        notes: get("notes"),
        labels: get("labels").split(",").map(x => x.trim()).filter(Boolean),
      }), "Added to the manager board").then(r => { if (r) form.reset(); });
      return;
    }
    if (kind === "fm-update") {
      mutate(() => api("POST", "/api/fleet/board/" + encodeURIComponent(form.dataset.id) + "/update",
        { title: get("title"), notes: get("notes") }), "Saved");
      return;
    }
    if (kind === "fm-move") {
      const lane = get("lane");
      mutate(() => api("POST", "/api/fleet/board/" + encodeURIComponent(get("id")) + "/move",
        { to_list: lane, to_state: fmLaneState(lane) }));
      return;
    }
    if (kind === "drawer-update") {
      mutate(() => sendAction(form.dataset.factory, get("ticket_id"), "ticket.update",
        { title: get("title"), notes: get("notes") }), "Saved");
      return;
    }
    if (kind === "drawer-move") {
      const lane = get("lane");
      if (lane === "shipped" || lane === "other") return;
      // Canonical lanes carry their move payload; a factory's own extra
      // lane (provider / custom / release) moves by its raw name.
      const payload = MOVE[lane] || { to_list: lane, to_state: "queued" };
      sendAction(get("factory_ref"), get("ticket_id"), "ticket.move", payload,
        "Move requested — the factory applies it on next contact");
      return;
    }
    if (kind === "drawer-comment") {
      sendAction(get("factory_ref"), get("ticket_id"), "ticket.comment", { text: get("text") },
        "Comment posted");
      form.reset();
      return;
    }
    if (kind === "drawer-route") {
      routeTicket(get("from_factory"), get("ticket_id"), get("target"), get("backlog_id"),
        (findTicket(get("from_factory"), get("ticket_id")) || {}).title);
      return;
    }
    if (kind === "epic-new") {
      mutate(() => api("POST", "/api/fleet/epics", {
        title: get("title"), train: get("train"), description: get("description"), acceptance: get("acceptance"),
      }), "Epic created").then(r => { if (r) form.reset(); });
      return;
    }
    if (kind === "epic-edit") {
      mutate(() => api("POST", "/api/fleet/epics/" + encodeURIComponent(get("id")) + "/update", {
        title: get("title"), train: get("train"), description: get("description"),
        acceptance: get("acceptance"), status: get("status"),
      }), "Epic saved").then(r => { if (r) { ui.editingEpic = null; render(); } });
      return;
    }
    if (kind === "slice-new") {
      mutate(() => api("POST", "/api/fleet/epics/" + encodeURIComponent(get("epic_id")) + "/slices", {
        factory_ref: get("factory_ref"), version: get("version"), lane: get("lane"),
      }), "Slice added");
      return;
    }
    if (kind === "slice-stage") {
      mutate(() => api("POST", "/api/fleet/epics/" + encodeURIComponent(get("epic_id")) + "/slices", {
        factory_ref: get("factory_ref"), version: get("version"), lane: get("lane"), stage: get("stage"),
      }), "Stage set to " + get("stage"));
      return;
    }
    if (kind === "shape-new") {
      mutate(() => api("POST", "/api/fleet/lane-shapes", {
        name: get("name"), lanes: get("lanes").split(",").map(x => x.trim()).filter(Boolean),
      }), "Lane shape saved").then(r => { if (r) form.reset(); });
      return;
    }
  }

  function onInput(e) {
    if (e.target.id === "boardSearch") { ui.search = e.target.value; applySearch(); }
    if (e.target.id === "actSearch" || e.target.id === "actFactory") applyActivityFilter();
  }

  function onChange(e) {
    if (e.target.dataset && e.target.dataset.act === "toggle-empty") {
      ui.showEmpty = e.target.checked;
      render();
    }
    if (e.target.id === "msgFactory") fillTicketSelect(e.target.value, "");
    if (e.target.id === "actFactory" || e.target.id === "actSearch") applyActivityFilter();
  }

  function applySearch() {
    const q = ui.search.toLowerCase();
    let shown = 0;
    $$("#app .tcard").forEach(c => {
      const hit = !q || c.textContent.toLowerCase().includes(q);
      c.style.display = hit ? "" : "none";
      if (hit) shown++;
    });
    const cnt = $("#searchCount");
    if (cnt) cnt.textContent = q ? shown + " match" + (shown === 1 ? "" : "es") : "";
  }

  function fillTicketSelect(factoryRef, selected) {
    const sel = $("#msgTicket");
    if (!sel) return;
    const f = findFactory(factoryRef);
    const tickets = (f && f.tickets) || [];
    sel.innerHTML = "<option value=''>— none —</option>" + tickets.map(t =>
      "<option value='" + esc(t.id) + "'" + (String(t.id) === String(selected) ? " selected" : "") + ">" +
      esc(t.id + " · " + (t.title || "")) + "</option>").join("");
  }

  function onKeydown(e) {
    if (e.key === "Escape" && ui.drawer && !$(".modal-backdrop")) closeDrawer();
  }

  /* ---------- drag & drop ---------------------------------------------------------- */

  let drag = null;

  function onDragStart(e) {
    const card = e.target.closest("[data-drag]");
    if (!card || card.dataset.nodrag) return;
    try {
      drag = JSON.parse(card.dataset.drag);
      card.classList.add("dragging");
      e.dataTransfer.setData("text/plain", drag.ticket || drag.id || "");
      e.dataTransfer.effectAllowed = "move";
    } catch (_) { drag = null; }
  }

  function onDragEnd() {
    drag = null;
    $$(".dragging").forEach(x => x.classList.remove("dragging"));
    $$(".dragover").forEach(x => x.classList.remove("dragover"));
  }

  function onDragOver(e) {
    if (!drag) return;
    const zone = e.target.closest("[data-drop]");
    if (!zone) return;
    e.preventDefault();
    zone.classList.add("dragover");
  }

  function onDragLeave(e) {
    const zone = e.target.closest("[data-drop]");
    if (zone) zone.classList.remove("dragover");
  }

  function onDrop(e) {
    const zone = e.target.closest("[data-drop]");
    if (zone) zone.classList.remove("dragover");
    if (!zone || !drag) return;
    e.preventDefault();
    let spec;
    try { spec = JSON.parse(zone.dataset.drop); } catch (_) { return; }

    if (drag.kind === "ticket" && spec.kind === "lane") {
      if (drag.lane === spec.lane) return;
      if (spec.lane === "shipped") { toast("Shipped holds release records, not tickets.", "info"); return; }
      const payload = MOVE[spec.lane];
      if (!payload) return;
      sendAction(drag.factory, drag.ticket, "ticket.move", payload,
        "Move requested — the factory applies it on next contact");
    } else if (drag.kind === "ticket" && spec.kind === "route") {
      if (spec.target === drag.factory) return;
      const t = findTicket(drag.factory, drag.ticket);
      routeTicket(drag.factory, drag.ticket, spec.target, drag.backlog, t ? t.title : "");
    } else if (drag.kind === "fm" && spec.kind === "fm-lane") {
      if (drag.lane === spec.lane) return;
      mutate(() => api("POST", "/api/fleet/board/" + encodeURIComponent(drag.id) + "/move",
        { to_list: spec.lane, to_state: fmLaneState(spec.lane) }));
    }
    drag = null;
  }

  /* ---------- live updates ------------------------------------------------------------- */

  function live() {
    if (BAKED) return;
    // SSE pushes on any count change; a slow interval catches anything the
    // fingerprint misses (and doubles as the no-SSE fallback).
    setInterval(() => { if (!document.hidden) refresh().catch(() => {}); }, 20000);
    if (!window.EventSource) return;
    try {
      const es = new EventSource("/api/fleet/stream");
      es.onmessage = () => { refresh().catch(() => {}); };
    } catch (_) { /* the interval above is the fallback */ }
  }

  /* ---------- boot ------------------------------------------------------------------------- */

  function boot() {
    ui.page = ROUTES[location.pathname] || "overview";
    // A baked boot may pin the starting page (docs screenshots, previews
    // served from a path that is not a route).
    if (BOOT.page) {
      const pinned = ROUTES["/" + String(BOOT.page).replace(/^\//, "")];
      if (pinned) ui.page = pinned;
    }
    const qp = new URLSearchParams(location.search);
    if (qp.get("factory")) ui.msgFactory = qp.get("factory");
    if (qp.get("t")) {
      const idx = qp.get("t").indexOf(":");
      if (idx > 0) ui.drawer = { kind: "ticket", key: qp.get("t").slice(0, idx) + "|" + qp.get("t").slice(idx + 1) };
      ui.page = "board";
    }
    render();
    if (!BAKED) {
      refresh().catch(e => {
        $("#app").innerHTML = "<div class='skeleton'>Could not load the fleet snapshot: " + esc(e.message) + "</div>";
      });
      live();
    }
  }

  document.addEventListener("click", onClick);
  document.addEventListener("submit", onSubmit);
  document.addEventListener("input", onInput);
  document.addEventListener("change", onChange);
  document.addEventListener("keydown", onKeydown);
  document.addEventListener("dragstart", onDragStart);
  document.addEventListener("dragend", onDragEnd);
  document.addEventListener("dragover", onDragOver);
  document.addEventListener("dragleave", onDragLeave);
  document.addEventListener("drop", onDrop);
  document.addEventListener("dblclick", (e) => {
    if (e.target.closest && e.target.closest("#fleetMap")) { ui.mapZoom = 0; mapZoomApply(); }
  });

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();