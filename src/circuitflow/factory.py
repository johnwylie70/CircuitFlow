"""The factory: a plant that works a board through stations, exactly as the
Circuitry factory does.

    release_factory = factory(
        board="local", queue={"status": "Ready for Factory", "label": "factory-ready"},
        lanes=3, worktrees=True,
        pipeline=["plan", "build", "validate", review],
        loopbacks={"validate": "build", "review": "build"},
        gate="human",
        then=["integrate", "deploy", "release-pr"],
    )
    release_factory.serve()      # or .once() for one batch (CI)

`serve()` is the plant loop: watch the board, claim ready tickets, let the
manager allocate them to lanes, run each ticket's lane (the station loop —
the pipeline, or your own longform body) in its lane, park finished tickets
at the human gate, and KEEP CLAIMING while a pass waits there. A pass holds
before its `then` steps until a person drains the gate; the plant never
does. Gate dispositions arrive by board update (the served board / an
external tool) or by a `gate_handler` callable in tests and embedding.

The longform is the same plant with a custom lane subflow:

    @factory(board="local", queue={...}, gate="human", lanes=3, name="release")
    def release_lane(ticket, stations):
        built = stations.build(ticket)
        if not stations.validate(built)["passed"]:
            built = stations.build(built)
        return built

    release = release_lane  # the plant (the decorator rebound the name)

The decorator rebinds the function name to the plant itself
(`release.serve()`), not to the function — hence the alias: the lane
function keeps its own name, the plant carries the plant name.
`serve()` is the plant loop — watcher claims ready
tickets from the queue (intake), the manager allocates them to lanes and
worktrees, each lane thread runs this body once per ticket, finished
passes park at the gate, then-steps run, and the watcher keeps claiming
while a pass waits. The runtime owns intake, manager, lanes, worktrees,
gate and report around the lane interior; only the interior is yours.
"""

from __future__ import annotations

import importlib.util
import inspect
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from .board import MemoryBoard, PostgresBoard, SqliteBoard, check_board
from .board_server import BoardConfig, BoardServer
from .fleet import (FleetError, FleetEventLog, RemoteFactory, apply_fleet_action,
                    fleet_info, load_fleet_credential, normalise_fleet_config,
                    resolve_deploy_targets)
from .harness.api import harness as _harness
from .models.base import AuthError, CircuitFlowError, ModelReplyError, ProviderDown, RateLimit
from .tools import define_tool


from .debuglog import get_logger

_log = get_logger("factory")


class _PlantStopped(Exception):
    """The plant was stopped mid-retry: the ticket stays in its lane, unfiled."""


def _usage_amounts(usage: Any) -> Dict[str, int]:
    """One run's reported usage → {"input", "output"} (junk/absent → zeros).

    Accepts the shapes the runtime produces: a harness result's
    {"prompt", "completion"}, a Usage object's fields, or a custom
    station's {"inputTokens", "outputTokens"}. Only REAL provider counts
    ever arrive here — estimates are never recorded as fact."""
    def _n(*names: str) -> int:
        for name in names:
            value = usage.get(name) if isinstance(usage, dict) else getattr(usage, name, None)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
                return int(value)
        return 0
    if usage is None:
        return {"input": 0, "output": 0}
    return {"input": _n("input", "prompt_tokens", "promptTokens", "prompt", "input_tokens", "inputTokens"),
            "output": _n("output", "completion_tokens", "completionTokens", "completion", "output_tokens", "outputTokens")}


def _is_infra_failure(exc: Exception) -> bool:
    """Connection/provider failures ride the cycle; model quirks don't.

    Mirrors Circuitry's infraFailure mark: network down, provider down, no
    credits/subscription — the run could not REACH a model. Versus a model
    quirk (no-exit, empty reply, step limit), which is terminal after one retry.
    """
    return isinstance(exc, (ProviderDown, RateLimit, AuthError, ConnectionError, TimeoutError))


def _probe_capabilities(models: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """What this plant can actually do at startup (owner, 2026-12-15):
    a deployed/server plant cannot assume a browser exists. Probes for a
    chromium binary and Playwright, and checks whether the review/visualqa
    presets grant any browser tool — visual review is only "available"
    when BOTH a browser runtime and a station tool grant exist. Where
    they don't, Review is told to pass on visual (complete stating there
    is no visual surface) instead of giving up for lack of a browser:
    capability varies by deployment and by model binding (a CLI model
    with a configured browser MCP is a different factory's answer)."""
    binary = next((shutil.which(n) for n in
                   ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "chrome", "msedge")
                   if shutil.which(n)), None)
    try:
        playwright = importlib.util.find_spec("playwright") is not None
    except Exception:
        playwright = False
    review_tools = ROLES.get("review", {}).get("tools", ()) if "ROLES" in globals() else ()
    station_browser = any(("browser" in t or "playwright" in t or "screenshot" in t) for t in review_tools)
    return {
        "browser_binary": binary,
        "playwright": playwright,
        "station_browser_tools": station_browser,
        "visual_review_available": bool(station_browser and (binary or playwright)),
        # The bindings in force: capability is per-model-configuration —
        # changing manager/station models changes what tools a station
        # can actually use (a CLI model may carry its own browser MCP;
        # the plant only counts what IT grants).
        "models": models or {},
    }
from .stations import ROLES, Station, make_station, resolve_station, station_key


# ---------------------------------------------------------------------------
# The manager: ready tickets -> a validated lane plan. AI by default in the
# design (a board is rarely clean); deterministic here is the clean-board
# mode, and a custom callable may judge instead.
# ---------------------------------------------------------------------------

def _parent_of(ticket: Dict[str, Any]) -> Optional[str]:
    value = ticket.get("parent_id") or ticket.get("parentId") or ticket.get("parent")
    return str(value) if value else None


def _deps_of(ticket: Dict[str, Any]) -> List[str]:
    return [str(d) for d in (ticket.get("depends_on") or ticket.get("dependsOn") or [])]


#: The spec's LANDS-AS selector (user data on the spec card, like dependsOn):
#: "shared" builds in the main checkout and ships with the plant; "branch"
#: is a complete epic on its own feature branch/worktree that merges alone;
#: "experimental" is isolated like branch but never auto-merges — only the
#: user promoting the spec (to branch/shared) lets it land. The selector is
#: authoritative over manager/factory worktree policy; the manager may
#: suggest, never flip it.
LANDS_AS_VALUES = ("shared", "branch", "experimental")


def _lands_as_value(record: Dict[str, Any]) -> Optional[str]:
    value = record.get("lands_as") or record.get("landsAs")
    return str(value) if str(value) in LANDS_AS_VALUES else None


def _lands_as_of(ticket: Dict[str, Any], board: Any = None) -> Optional[str]:
    """The selector for a ticket: its own, else its parent spec's."""
    own = _lands_as_value(ticket)
    if own:
        return own
    parent = _parent_of(ticket)
    if board is not None and parent:
        try:
            spec = board.get(parent)
        except Exception:
            spec = None
        if spec:
            return _lands_as_value(spec)
    return None


def _worktree_decision_for_lands(lands: str, feature_key: Any) -> Any:
    if lands == "shared":
        return False  # False = work in the main checkout (see ensure_worktree)
    return {"key": str(feature_key), "scope": "spec", "lands_as": lands}


class DefaultManager:
    """Deterministic allocation with feature grouping (advisory, §2 claim).

    The spec is the feature: tickets sharing a parent form one feature, a
    `dependsOn` chain is one feature in order, independent tickets are
    their own. The lane pool serves **one feature per lane**: this batch
    takes each feature's first eligible ticket (dependencies done), lanes
    fill feature by feature, and a chain advances one link per claim —
    a single-lane plant degenerates to a total order. The grouping is
    stamped on each ticket as `thread_group` for the board to show.

    The manager also DECIDES THE TREES (conceptual §1: "the manager
    decides the trees, the stations build in them"): each assignment
    carries a `worktree` decision — a shared key per feature under spec
    scope, per ticket under ticket scope, the batch under release scope,
    or False when worktrees are off. The factory honours the decision,
    opening the tree only when Build first needs it.
    """

    def __init__(self, worktree_scope: str = "ticket", worktrees: bool = False) -> None:
        self.worktree_scope = worktree_scope
        self.worktrees = worktrees

    def _worktree_decision(self, ticket: Dict[str, Any], feature_id: str, members: int = 1) -> Any:
        if not self.worktrees:
            return False
        lands = _lands_as_value(ticket)
        if lands:
            return _worktree_decision_for_lands(lands, feature_id)
        if self.worktree_scope == "release":
            return {"scope": "release"}
        # Shared per feature: a feature's tickets build in ONE tree (they
        # build on each other's edits), whether grouped by spec parent or
        # by dependency chain. Standalone tickets get their own.
        if self.worktree_scope == "spec" or members > 1 or _parent_of(ticket):
            return {"key": feature_id, "scope": "spec"}
        return {"key": ticket["id"], "scope": "ticket"}

    def plan(self, ready: List[Dict[str, Any]], free_lanes: int,
             done_ids: frozenset = frozenset()) -> List[Dict[str, Any]]:
        done = set(done_ids)
        eligible = [t for t in ready if set(_deps_of(t)).issubset(done)]
        if free_lanes < 1 or not eligible:
            return []
        by_id = {t["id"]: t for t in ready}

        def feature_of(ticket: Dict[str, Any]) -> Any:
            parent = _parent_of(ticket)
            if parent:
                return parent, "spec parent"
            # Follow the dependency chain to its root within the ready set.
            seen = set()
            current = ticket
            while True:
                deps = [by_id[d] for d in _deps_of(current) if d in by_id and d not in seen]
                if not deps:
                    break
                seen.add(current["id"])
                current = deps[0]
            root_parent = _parent_of(current)
            if root_parent:
                return root_parent, "spec parent"
            return current["id"], ("dependsOn chain" if current["id"] != ticket["id"] else "standalone")

        groups: Dict[str, Dict[str, Any]] = {}
        order: List[str] = []
        for ticket in eligible:
            fid, reason = feature_of(ticket)
            if fid not in groups:
                groups[fid] = {"id": fid, "reason": reason, "members": []}
                order.append(fid)
            groups[fid]["members"].append(ticket["id"])

        assignments: List[Dict[str, Any]] = []
        lane = 0
        for fid in order:
            if lane >= free_lanes:
                break
            group = groups[fid]
            first_id = group["members"][0]
            first_ticket = next(t for t in eligible if t["id"] == first_id)
            assignments.append({
                "ticket_id": first_id, "lane": lane,
                "feature": {"id": fid, "members": list(group["members"]),
                            "order": lane, "reason": group["reason"]},
                "worktree": self._worktree_decision(first_ticket, fid, len(group["members"])),
            })
            lane += 1
        return assignments


def _coerce_plan(raw: Any, ready: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """A manager's answer -> assignments. Ids, tickets, or assignment dicts."""
    if raw is None:
        return []
    by_id = {t["id"]: t for t in ready}
    assignments: List[Dict[str, Any]] = []
    for index, item in enumerate(raw):
        if isinstance(item, str):
            assignments.append({"ticket_id": item, "lane": index})
        elif isinstance(item, dict):
            ticket_id = item.get("ticket_id") or item.get("id")
            if ticket_id is None and item.get("title") is not None:
                # A bare ticket the manager handed back: match by identity.
                ticket_id = item.get("id")
            if ticket_id is None:
                raise ValueError("manager plan entry has no ticket id: %r" % (item,))
            assignments.append({
                "ticket_id": str(ticket_id),
                "lane": item.get("lane", index),
            })
        else:
            raise ValueError("manager plan entries must be ids or dicts, got %r" % (item,))
    return assignments


def _validate_plan(assignments: List[Dict[str, Any]], ready: List[Dict[str, Any]],
                   free_lanes: int) -> List[Dict[str, Any]]:
    ready_ids = {t["id"] for t in ready}
    seen = set()
    for assignment in assignments:
        ticket_id = assignment["ticket_id"]
        if ticket_id in seen:
            raise ValueError("manager plan assigns ticket %r twice" % ticket_id)
        seen.add(ticket_id)
        if ticket_id not in ready_ids:
            raise ValueError("manager plan assigns unready ticket %r" % ticket_id)
    if len(assignments) > free_lanes:
        raise ValueError(
            "manager plan assigns %d tickets to %d free lane(s)" % (len(assignments), free_lanes)
        )
    return assignments


class Manager:
    """A declared manager: a callable the plant asks for an allocation plan.

    The callable receives the ready tickets (dicts) and returns ids,
    tickets, or assignment dicts — the plant validates the plan before
    acting on it, whoever made it.
    """

    def __init__(self, fn: Callable[..., Any], *, model: Any = "default",
                 brief_file: Optional[str] = None) -> None:
        self.fn = fn
        self.model = model
        self.brief_file = brief_file
        setattr(self, "__circuitflow_manager__", {
            "model": model if isinstance(model, str) else getattr(model, "name", ""),
            "brief_file": brief_file,
        })

    def plan(self, ready: List[Dict[str, Any]], free_lanes: int,
             done_ids: frozenset = frozenset()) -> List[Dict[str, Any]]:
        try:
            raw = self.fn([dict(t) for t in ready])
        except TypeError:
            raw = self.fn(ready, free_lanes)  # type: ignore[call-arg]
        return _validate_plan(_coerce_plan(raw, ready), ready, free_lanes)


def manager(_fn: Optional[Callable[..., Any]] = None, *, model: Any = "default",
            brief_file: Optional[str] = None) -> Any:
    """Declare a factory's manager when the default allocation is not enough."""

    def decorate(fn: Callable[..., Any]) -> Manager:
        return Manager(fn, model=model, brief_file=brief_file)

    return decorate(_fn) if _fn is not None else decorate


def _resolve_manager(spec: Any) -> Any:
    if spec is None:
        return DefaultManager()
    if isinstance(spec, (Manager, DefaultManager)):
        return spec
    if callable(spec):
        return Manager(spec)
    raise TypeError("manager must be a callable, a @manager, or None (the default) — got %r" % (spec,))


# ---------------------------------------------------------------------------
# The manager session: the utility-model overlay (advisory over the floor).
# Ported from Circuitry's manager-plan.ts: a harness session with read-only
# repo/board tools and ONE write verb, `schedule`. It decides features,
# order, lanes and the worktrees (its feature names become branches);
# the executor stamps and runs them. Any failure leaves the deterministic
# floor standing — the manager never blocks the claim.
# ---------------------------------------------------------------------------

def _project_text(root: Path, *parts: str) -> Optional[str]:
    """Read a supplied project file (manager/brief) when present and non-empty."""
    try:
        path = root.joinpath(*parts)
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace").strip()
            if text:
                return text
    except Exception:
        return None
    return None


MANAGER_BRIEF = (
    "You are the factory's WORK MANAGER — the stations' boss. You sequence the plant: which tickets form one feature, "
    "what must be done in order, what runs in parallel, and which worktree each feature works in. You do not build anything."
    "\n\nTHE STRUCTURE IS LAW: a ticket's depends_on rows are USER DATA — read them, never re-derive or second-guess them. "
    "THE SPEC IS THE FEATURE: tickets split from the same spec belong together (each references the spec it came from). "
    "Everything else you judge yourself."
    "\n\nUNLINKED TICKETS ARE YOUR JOB: when a ticket arrives with no rows and no spec reference, decide what it belongs "
    "with — from the ticket trails (was it chained before? what did the human say?), and ONLY when that evidence is "
    "silent, from reading the repo (read-only). If two unlinked tickets would touch the same area, chain them "
    "(\"after: X\") and say why."
    "\n\nREAD CODE ONCE. You inspect the repo to answer a question a tag or trail cannot; your answer becomes a tag. "
    "You never re-read code for a ticket you have already concluded on, and you never read code at merge time."
    "\n\nTHE TRAIL IS MEMORY: a ticket that failed, went to Triage and returned is not a stranger — its report log says "
    "what happened last pass. Allocate differently when the history says so, and say it in a comment."
    "\n\nTEST GUIDANCE: the factory tells each station its test environment and test strategy automatically — you do "
    "not choose them. When a ticket needs something SPECIAL for its test — a simulator, a database, a fixture, a "
    "second service — say it in that ticket's comment; your words ride its trail into the station's brief."
    "\n\nEVERY DECISION CARRIES ITS REASON — the reason is the audit trail. One schedule call submits the whole plan; "
    "without it nothing you decided happens."
)

MANAGER_INSTRUCTIONS = (
    "THE INPUT: the claimable batch (ticket id, title, notes, depends_on rows), each ticket's trail excerpt "
    "(what happened on the floor before), the board's state of play (all lanes, not just Queued), the lane count "
    "your plan must fit, and the worktree-scope policy."
    "\n\nTHE BOARD TOOLS: board_overview (the whole board's state of play), board_search (find related work) and board_fetch (a ticket in full). Read-only — never move or file through them."
    "\n\nTHE FILE TOOLS: read / list / search — READ-ONLY repo inspection for the inference case. No shell, no writes; you are not a builder."
    "\n\nTHE EXIT: call schedule ONCE with your whole plan — every feature as { name, members, reason } (members in the "
    "order the work must run, dependencies first; the name becomes the worktree branch factory/<name>), plus an optional "
    "comment per ticket for its report log (\"from manager\": allocations, history you used, escalations). Then call complete."
    "\n\nNEVER BLOCK THE PLANT: if the evidence does not support a judgment, leave the ticket ungrouped (each ungrouped "
    "ticket is its own lane) rather than guessing. A missing plan is survivable; a wrong one is not."
    "\n\nGROUPING CRITERION (bench-hardened, parity with Circuitry): sharing a WORD or topic in titles is NOT a "
    "relationship. Group ungrouped tickets only when one consumes another's output (its notes build on/require "
    "the other's work), or their notes describe the same code being built on in sequence. A ticket that merely "
    "mentions the same topic as a feature — \"independent task … auth\" — stays ungrouped."
)

#: The spec-split brief, mirroring Circuitry's spec-split harness prompts.
#: Like a station brief it can be replaced per project: put the text in
#: `<project>/briefs/spec-split.md`, or name a file with
#: `factory(spec_split_brief_file=...)`.
SPEC_SPLIT_BRIEF = (
    "You plan work for a software factory. You read a spec and break it down into "
    "logical chunks of work — each chunk something we could verify when it is done. "
    "You cannot ask questions: decide and act.\n\n"
    "SIZING — THE JOB DECIDES THE COUNT, NEVER A TEMPLATE. A ticket is one "
    "deliverable that goes through the whole pipeline (plan, build, validate, "
    "review); it is not an implementation step — Plan expands each ticket into its "
    "steps, files and checks, so a build's own implementation steps are never "
    "tickets. Split only where the spec genuinely has separate deliverables with "
    "their own acceptance, or a prerequisite that must land first. A spec naming "
    "several capabilities (auth, submission, review and reporting in one platform) "
    "is several tickets — never one. One ticket is valid for a small coherent job; "
    "every extra ticket costs a full pipeline walk.\n\n"
    "RESEARCH FIRST: when acceptance depends on reference material that is not in "
    "the repo (an original game's sprites and gameplay constants, an external "
    "API's behaviour, a regulation's text), the first job is that research "
    "deliverable — name the material itself (a reference pack: constants, artwork "
    "sources, timings, links), and make its notes say what it must yield. Jobs "
    "that consume it set depends_on on it. A prerequisite that must be produced or "
    "found is still a job; do not collapse it into the ticket it enables.\n\n"
    "ARTEFACTS: when a ticket's deliverable is material another step consumes, "
    "name that material itself as the deliverable — an artefact, not a note that "
    "records or describes it.\n\n"
    "Each job's notes use labelled sections, each label alone on its own line "
    "(no colon), content on the next line, sections separated by a blank line:\n"
    "Objective\n"
    "<one to three sentences, pointing at the spec rather than restating it>\n\n"
    "Done when\n"
    "<acceptance Validate can prove against the real thing; covers every "
    "deliverable the Objective names>\n\n"
    "Serves\n"
    "<the spec clause it serves>\n\n"
    "Read\n"
    "spec: <title>\n"
    "Omit the Read section when there is no file beyond the spec itself. Lists "
    "use \"-\" at the line start, or numbers where order matters. Specs are "
    "abstract — outcomes, never file paths; put no file paths in tickets (Plan "
    "researches the repo), and do not restate the spec.\n\n"
    "If one job consumes another's output, set depends_on explicitly; the order "
    "of the jobs array is not a dependency.\n\n"
    "File the jobs with the split tool when one is offered (depends_on entries "
    "are 1-based positions in the jobs array, or sibling titles). Without tools, "
    "reply with JSON only: {\"jobs\": [{\"title\": \"...\", \"notes\": \"...\", "
    "\"depends_on\": [1]}]} — same depends_on rule. Never more than 12 jobs."
)

#: How a harness-model split run uses its tools (the one-shot CLI fallback
#: ignores this — a delegated CLI model cannot call our functions, the same
#: limitation Circuitry's CLI split route answers with its MCP server).
SPEC_SPLIT_INSTRUCTIONS = (
    "Your tools (the only board writes this run has):\n"
    "- board_overview / board_search / board_fetch — read the board "
    "(specs, backlog titles, related work) before you plan.\n"
    "- split(jobs) — THE planning verb: file the whole split in ONE call. "
    "Each job files to Backlog as a child of this spec; explicit depends_on "
    "entries (1-based positions, sibling titles or ids) win, otherwise the "
    "job carries no dependencies. Titles already filed from this spec are "
    "skipped, so repeating a split is safe.\n"
    "- create(title, notes, depends_on) — file ONE additional Backlog ticket.\n\n"
    "Call split exactly once with the whole jobs array, then call complete. "
    "If a tool call is refused, report the refusal in your summary and stop "
    "— never work around it. The machinery acts on the tool calls; your "
    "reply text is just a note."
)

_SCHEDULE_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "features": {
            "type": "array",
            "description": "The features you formed. Members by ticket id, in run order (dependencies first).",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Short kebab-case feature name — it names the worktree branch: factory/<name>."},
                    "members": {"type": "array", "items": {"type": "string"}, "description": "Ticket ids, in run order."},
                    "reason": {"type": "string", "description": "Why these form one feature, and the order's logic."},
                },
                "required": ["name", "members", "reason"],
            },
        },
        "comments": {
            "type": "array",
            "description": "Optional per-ticket comments for the report log ('from manager').",
            "items": {
                "type": "object",
                "properties": {"itemId": {"type": "string"}, "text": {"type": "string"}},
                "required": ["itemId", "text"],
            },
        },
    },
    "required": ["features"],
}


def _manager_groups_from_schedule(features: Any, valid_ids: Any) -> List[Dict[str, Any]]:
    groups: List[Dict[str, Any]] = []
    for feature in features or []:
        if not isinstance(feature, dict):
            continue
        members = [str(m) for m in (feature.get("members") or []) if str(m) in valid_ids]
        if len(members) < 2:
            continue
        slug = re.sub(r"[^a-z0-9]+", "-", str(feature.get("name") or "feature").lower()).strip("-")[:30] or "feature"
        groups.append({
            "id": "feat-%s" % slug, "slug": slug, "members": members,
            "reason": str(feature.get("reason") or "the work manager linked these tickets")[:300],
        })
    return groups


_CLUSTER_STOPWORDS = {
    "task", "ticket", "work", "item", "update", "add", "the", "and", "for", "with", "from", "this",
    "that", "when", "then", "into", "over", "back", "needs", "need",
}


def _candidate_clusters(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Lexical candidate clusters over ungrouped tickets (parity with
    Circuitry's candidateClusters): rare-token overlap as attention
    scaffolding for the manager session — suggestions to verify by
    consumption, never decisions."""
    if len(items) < 2:
        return []

    def tokens_of(t: Dict[str, Any]) -> set:
        text = ("%s %s" % (t.get("title", ""), t.get("notes") or "")).lower()
        return {tok for tok in re.findall(r"[a-z][a-z0-9-]{3,}", text) if tok not in _CLUSTER_STOPWORDS}

    per_item = [tokens_of(t) for t in items]
    df: Dict[str, int] = {}
    for toks in per_item:
        for tok in toks:
            df[tok] = df.get(tok, 0) + 1
    parent = {t["id"]: t["id"] for t in items}

    def find(x: str) -> str:
        root = x
        while parent[root] != root:
            root = parent[root]
        while parent[x] != root:
            parent[x], x = root, parent[x]
        return root

    token_items: Dict[str, List[str]] = {}
    for ticket, toks in zip(items, per_item):
        for tok in toks:
            if 2 <= df.get(tok, 0) <= 6:
                token_items.setdefault(tok, []).append(ticket["id"])
    for ids in token_items.values():
        for other in ids[1:]:
            ra, rb = find(ids[0]), find(other)
            if ra != rb:
                parent[ra] = rb
    by_root: Dict[str, List[str]] = {}
    for ticket in items:
        by_root.setdefault(find(ticket["id"]), []).append(ticket["id"])
    clusters = []
    for members in by_root.values():
        if len(members) < 2:
            continue
        toks = sorted({tok for tid in members
                       for tok in per_item[[t["id"] for t in items].index(tid)]
                       if 2 <= df.get(tok, 0) <= 6})
        clusters.append({"members": members, "tokens": toks})
    return clusters


def _classify_roadblock(reason: str, role: str = "station") -> Dict[str, Any]:
    """THE LINE MANAGER classifier (parity with Circuitry): a station
    roadblock is classified before it can reach the user. Allocation
    errors and transient infra resolve internally (bounded retries);
    ticket-defect/external reach Triage WITH the manager's question."""
    r = " %s " % str(reason or "").lower()
    if re.search(r"provider|503|502|timed?\s*out|timeout|connection|rate limit|too many requests|credit|model unavailable|offline|overloaded|quota", r):
        return {"class": "infra", "action": "retry",
                "note": "transient infrastructure failure — retry a fresh pass (fallback model rides the chain)"}
    # External before allocation: "permission denied pushing to the
    # release branch" is blocked on access, not allocation (bench finding).
    if re.search(r"credential|api key|access token|permission denied|waiting for (approval|access)|customer must|external (service|approval)|sign-off|sign off", r):
        return {"class": "external", "action": "triage",
                "note": "needs something only the customer can provide",
                "question": "The %s station is blocked on access/approval outside the project. What should be provided, and by whom?" % role}
    if re.search(r"worktree|branch|checkout|checked out|fork|wrong (folder|directory|tree|lane)|lane (wrong|conflict)|file locked|locked by|conflict.*parallel|parallel.*conflict|prerequisite|missing dependency|depends on", r):
        return {"class": "allocation", "action": "reallocate",
                "note": "allocation error (workspace/branch/order) — re-batch under manager allocation, no customer input needed"}
    return {"class": "ticket-defect", "action": "triage",
            "note": "the ticket as written cannot be executed — needs a customer decision",
            "question": "The %s station could not complete this ticket: %s. What should change — the ticket text, "
                        "the reference material it needs, or the acceptance criteria?" % (role, str(reason or "")[:200])}


def _git_changed_files(root: Any) -> List[str]:
    """Files git saw change under root (machinery fact for ledger/lease
    when a station reports no structured files). Best-effort []."""
    if not root:
        return []
    try:
        out = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"],
                             capture_output=True, text=True, timeout=30).stdout or ""
    except Exception:
        return []
    files = []
    for line in out.splitlines():
        path = line[3:].strip().strip('"') if len(line) > 3 else ""
        if " -> " in path:
            path = path.rsplit(" -> ", 1)[-1].strip().strip('"')
        if path and not path.endswith("/"):
            files.append(path)
    return files


LINE_MANAGER_BRIEF = (
    "You are the factory's LINE MANAGER. A station has reported a roadblock. Classify it into exactly one class:\n"
    "- \"allocation\": the work is fine but was allocated wrong (workspace/branch/lane/order/prerequisite) — it will be re-allocated internally.\n"
    "- \"infra\": transient infrastructure (provider down, timeout, quota/credits) — it will be retried from a fresh pass.\n"
    "- \"ticket-defect\": the ticket as written cannot be executed (missing, ambiguous or conflicting) — it reaches the customer with your question.\n"
    "- \"external\": needs something only the customer can provide (credentials, access, approval) — it reaches the customer with your question.\n"
    "ONE classify call submits your verdict. When in doubt between allocation and ticket-defect, ask: could a different lane, branch, order or fresh pass plausibly fix this without the customer? If yes, allocation."
)

_CLASSIFY_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "class": {"type": "string", "enum": ["allocation", "infra", "ticket-defect", "external"]},
        "note": {"type": "string"},
        "question": {"type": "string"},
    },
    "required": ["class", "note"],
}


def _verdict_from_classify_payload(payload: Any) -> Optional[Dict[str, Any]]:
    """Validate a classifier payload (parity): class drives the action."""
    if not isinstance(payload, dict):
        return None
    mapping = {"allocation": "reallocate", "infra": "retry",
               "ticket-defect": "triage", "external": "triage"}
    cls = str(payload.get("class") or "")
    action = mapping.get(cls)
    note = str(payload.get("note") or "").strip()[:300]
    if not action or not note:
        return None
    verdict: Dict[str, Any] = {"class": cls, "action": action, "note": note}
    question = str(payload.get("question") or "").strip()[:600]
    if question:
        verdict["question"] = question
    return verdict


def _ledger_owner(board: Any, ticket: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The record carrying this ticket's ledger: its parent spec, itself
    for a spec, else the ticket (provisional ledger for orphans)."""
    if ticket.get("kind") == "spec":
        return ticket
    parent = _parent_of(ticket)
    if parent:
        try:
            spec = board.get(parent)
        except Exception:
            spec = None
        if spec:
            return spec
    try:
        return board.get(ticket["id"]) or ticket
    except Exception:
        return ticket


def _render_ledger_slice(ledger: Any, budget: int = 1600) -> str:
    """The bounded slice a lane envelope carries (parity with Circuitry's
    renderLedgerSlice): latest related files + recent roadblocks."""
    entries = [e for e in (ledger or []) if isinstance(e, dict)]
    if not entries:
        return ""
    latest: Dict[str, Dict[str, Any]] = {}
    for e in entries:
        if e.get("kind") == "file" and e.get("file"):
            latest.pop(e["file"], None)
            latest[e["file"]] = e
    lines = ["SPEC LEDGER — shared memory stamped by earlier tickets on this spec "
             "(related files and roadblocks already discovered; verify a listed file "
             "only if it differs from what you expect — do not rediscover the project):"]
    for e in list(latest.values())[-24:]:
        lines.append("- %s (%s, ticket %s)" % (e["file"], e.get("station", ""), e.get("ticket_id", "")))
    for e in [x for x in entries if x.get("kind") == "roadblock"][-3:]:
        lines.append("! roadblock (%s): %s" % (e.get("station", ""), str(e.get("text", ""))[:220]))
    return "\n".join(lines)[:budget]


def _stamp_spec_ledger(board: Any, ticket: Dict[str, Any], final: Dict[str, Any], reason: str = "", root: Any = None) -> None:
    """Executor-stamped at lane exit (parity): files from station artifacts
    + any roadblock land on the spec's ledger. Single writer — the plant."""
    owner = _ledger_owner(board, ticket)
    if not owner or "id" not in owner:
        return
    incoming: List[Dict[str, Any]] = []
    for station, art in (final.get("artifacts") or {}).items():
        if not isinstance(art, dict):
            continue
        files = list(art.get("files") or [])
        for nested_key in ("for_build", "for_check"):
            nested = art.get(nested_key)
            if isinstance(nested, dict):
                files += list(nested.get("files") or [])
        for f in files:
            if isinstance(f, str) and f:
                incoming.append({"kind": "file", "file": f, "station": str(station),
                                 "ticket_id": ticket["id"], "at": time.time()})
    # Machinery fact (live stations often report no structured files):
    # what git itself saw change in the project this lane.
    if root:
        station = "build" if "build" in (final.get("artifacts") or {}) else "station"
        for path in _git_changed_files(root):
            incoming.append({"kind": "file", "file": path, "station": station,
                             "ticket_id": ticket["id"], "at": time.time()})
    if reason:
        trail = final.get("trail") or []
        station = str(trail[-1].get("station") or "station") if trail and isinstance(trail[-1], dict) else "station"
        incoming.append({"kind": "roadblock", "text": str(reason)[:300], "station": station,
                         "ticket_id": ticket["id"], "at": time.time()})
    if not incoming:
        return
    merged = [dict(e) for e in (owner.get("ledger") or []) if isinstance(e, dict)]
    for e in incoming:
        if e["kind"] == "file":
            merged = [x for x in merged if not (x.get("kind") == "file" and x.get("file") == e["file"])]
        merged.append(e)
    board.update(owner["id"], ledger=merged[-200:])


def _render_manager_turn(batch: List[Dict[str, Any]], trails: Dict[str, str],
                         board_state: str, lane_count: int, scope: str,
                         settled: str = "", candidates: str = "") -> str:
    lines = ["THE BATCH (%d claimable tickets) — judge what is related and what must run in order:" % len(batch)]
    for ticket in batch:
        rows = ("\n  depends_on: %s" % ", ".join(_deps_of(ticket))) if _deps_of(ticket) else ""
        trail = ("\n  TRAIL (what happened before):\n" + "\n".join("    " + l for l in trails.get(ticket["id"], "").splitlines())) if trails.get(ticket["id"]) else ""
        lines.append("- [%s] %s%s\n  notes: %s%s" % (
            ticket["id"], ticket.get("title", ""), rows, str(ticket.get("notes") or "(none)")[:400], trail))
    if settled:
        lines += ["", "ALREADY SETTLED BY THE ROWS AND SPEC PARENTING (law — do not regroup, reorder or "
                      "second-guess these; judge only the tickets they do not cover):", settled]
    if candidates:
        lines += ["", "CANDIDATE CLUSTERS OVER THE UNGROUPED (suggestions only — verify each by consumption "
                      "per the grouping criterion; a shared word is NOT a relationship, and independents "
                      "appear here too):", candidates]
    lines += ["",
              "LANES AVAILABLE: %d. Features beyond the lanes queue behind them; within a feature the walk is sequential." % lane_count,
              "WORKTREE SCOPE POLICY: %s (a feature shares one worktree; the name you give becomes the branch)." % scope,
              "", "THE BOARD — the full picture, not just this batch:", board_state or "(the board is empty apart from this batch)"]
    return "\n".join(lines)


class _ManagerSession:
    """One utility-model harness run that submits a schedule, or None."""

    def __init__(self, factory: "Factory") -> None:
        self.factory = factory

    def plan(self, ready: List[Dict[str, Any]], done_ids: frozenset,
             floor: Optional[List[Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
        factory = self.factory
        model = self._model()
        if model is None or len(ready) < 2:
            return None
        board = factory._board
        submitted: Dict[str, Any] = {}

        def schedule(features: Any = None, comments: Any = None) -> str:
            if submitted:
                return "Plan already submitted — the first schedule wins. End your reply."
            submitted["features"] = features or []
            submitted["comments"] = comments or []
            return "Plan received and stamped. End your reply now."

        trails: Dict[str, str] = {}
        for ticket in ready:
            entries = [e for e in (ticket.get("trail") or []) if isinstance(e, dict)]
            trails[ticket["id"]] = "\n".join(
                "%s %s: %s" % (e.get("station") or e.get("event") or "", e.get("exit", ""),
                               e.get("summary") or e.get("findings") or e.get("reason") or "")
                for e in entries[-5:])
        by_lane: Dict[str, List[str]] = {}
        for ticket in board.list():
            lane = str(ticket.get("list") or ticket.get("state") or "?")
            line = str(ticket.get("title") or ticket["id"])
            if ticket.get("worktree"):
                line += " [tree: %s]" % ticket["worktree"]
            by_lane.setdefault(lane, []).append(line)
        board_state = "\n".join(
            "%s (%d):\n%s" % (lane, len(titles), "\n".join("  - " + t for t in titles))
            for lane, titles in by_lane.items())
        # The settled floor (bench parity): groups the deterministic core
        # formed from >=2-member features ride the turn as law; candidate
        # clusters scaffold the ungrouped remainder.
        settled_ids: set = set()
        settled_lines: List[str] = []
        for assignment in floor or []:
            feature = assignment.get("feature") or {}
            members = feature.get("members") or []
            if len(members) >= 2:
                settled_ids.update(members)
                settled_lines.append("- %s: %s — %s" % (feature.get("id"), ", ".join(members), feature.get("reason", "")))
        candidates = _candidate_clusters([t for t in ready if t["id"] not in settled_ids])
        turn = _render_manager_turn(ready, trails, board_state,
                                    factory._effective_lanes(), factory._worktree_scope(),
                                    settled="\n".join(settled_lines),
                                    candidates="\n".join(
                                        "- %s (shared: %s)" % (", ".join(c["members"]), ", ".join(c["tokens"][:6]))
                                        for c in candidates))

        def target(work: Dict[str, Any]) -> Dict[str, Any]:
            return work

        tools: List[Any] = ["read", "list", "search"] + factory._board_tools() + [
            define_tool(schedule, name="schedule",
                        description="Submit the whole claim plan in ONE call, then call complete.",
                        parameters=_SCHEDULE_SCHEMA)
        ]
        try:
            supplied = _project_text(factory._project_root(), "manager", "work-manager.md")
            runner = _harness(
                model=model,
                brief=supplied if supplied else MANAGER_BRIEF,
                context=None if supplied else MANAGER_INSTRUCTIONS,
                tools=tools, exits=["complete"], project=str(factory._project_root()),
            )(target)
            result = runner({"batch": [t["id"] for t in ready], "turn": turn})
            factory._record_token_usage(result.get("usage") if isinstance(result, dict) else None)
        except Exception as exc:
            _log.debug("manager session failed; deterministic floor stands: %s", str(exc)[:300])
            return None
        if not submitted:
            return None
        valid = {t["id"] for t in ready}
        groups = _manager_groups_from_schedule(submitted.get("features"), valid)
        comments = [c for c in (submitted.get("comments") or [])
                    if isinstance(c, dict) and str(c.get("itemId")) in valid]
        return {"groups": groups, "comments": comments}

    def _model(self) -> Any:
        factory = self.factory
        model = factory._picker_model("utility")
        if model is None:
            model = factory._effective_model()
        return factory._resolved_model(model)


# ---------------------------------------------------------------------------
# The `stations` proxy a longform lane body calls through.
# ---------------------------------------------------------------------------

_current_lane: ContextVar = ContextVar("circuitflow_current_lane", default=None)


class StationsProxy:
    """`stations.plan(work)`, `stations.build(work)`, … inside a lane.

    Bound to the lane that is running: each call runs that station with the
    lane's project folder. Outside a lane there is no station to call.
    """

    def _lane(self) -> Dict[str, Any]:
        lane = _current_lane.get()
        if lane is None:
            raise RuntimeError(
                "stations.* is only available inside a factory lane "
                "(a longform @factory body or a lane subflow)"
            )
        return lane

    def __getattr__(self, name: str) -> Callable[[Dict[str, Any]], Dict[str, Any]]:
        if name.startswith("_"):
            raise AttributeError(name)
        lane = self._lane()
        return lane["call_station"](name)

    def __getitem__(self, name: str) -> Callable[[Dict[str, Any]], Dict[str, Any]]:
        return self.__getattr__(name)

    def __repr__(self) -> str:
        return "<circuitflow stations proxy>"


#: The proxy a longform body imports: `from circuitflow import stations`.
stations = StationsProxy()


def _normalise_loopbacks(loopbacks: Optional[Dict[Any, Any]], pipeline_keys: List[str],
                         default_retries: int) -> Dict[str, Dict[str, Any]]:
    edges: Dict[str, Dict[str, Any]] = {}
    for source, spec in (loopbacks or {}).items():
        source_key = station_key(source, resolve_station(source))
        retries = default_retries
        target: Any = spec
        if isinstance(spec, tuple):
            target, retries = spec[0], int(spec[1])
        elif isinstance(spec, dict):
            target = spec.get("to") or spec.get("target")
            retries = int(spec.get("retries", default_retries))
        target_key = station_key(target, resolve_station(target))
        if source_key not in pipeline_keys:
            raise ValueError("loopback source %r is not in the pipeline (%s)" % (source_key, pipeline_keys))
        if target_key not in pipeline_keys:
            raise ValueError("loopback target %r is not in the pipeline (%s)" % (target_key, pipeline_keys))
        edges[source_key] = {"to": target_key, "retries": retries}
    return edges


_ENTRY_RESERVED = ("exit", "trace", "usage", "steps", "compacted")


def merge_station_result(work: Dict[str, Any], result: Dict[str, Any], station: str) -> Dict[str, Any]:
    """Thread the ticket envelope through one station call.

    A station returns only its exit payload; the next station needs the
    whole envelope. This is the merge the compact runtime applies per
    station, exposed for longform/LangGraph lane bodies (and the
    LangGraph bridge) so hand-written bodies thread identically:

    - result fields ride on top of the envelope (reserved session keys —
      exit/steps/usage/trace/compacted — never merge);
    - the result is kept keyed as `artifacts[station]`;
    - a trail entry for the station is appended;
    - Plan's sections are handed on as `plan_for_build`/`plan_for_check`.

    Library machinery — bodies call it, they don't edit it.
    """
    payload = {k: v for k, v in result.items() if k not in _ENTRY_RESERVED}
    merged = {**work, **payload}
    artifacts = {k: dict(v) for k, v in (work.get("artifacts") or {}).items()}
    artifacts[station] = {"status": result.get("exit", "complete"), **payload}
    merged["artifacts"] = artifacts
    if station == "plan":
        merged["plan_for_build"] = artifacts["plan"].get("for_build", artifacts["plan"])
        merged["plan_for_check"] = artifacts["plan"].get("for_check", artifacts["plan"])
    merged["trail"] = [*list(work.get("trail") or []), {
        "station": station, "exit": result.get("exit", "complete"), "at": time.time(),
        "summary": result.get("summary", ""), "findings": result.get("findings", ""),
        "reason": result.get("reason", "")}]
    return merged


class Factory:
    """A plant. Declare it with `factory(...)`; start it with serve()/once()."""

    def __init__(
        self,
        *,
        board: Any = "local",
        project: str = ".",
        queue: Optional[Dict[str, Any]] = None,
        manager: Any = None,
        lanes: int = 3,
        worktrees: bool = False,
        pipeline: Optional[Iterable[Any]] = None,
        lane: Optional[Callable[..., Any]] = None,
        loopbacks: Optional[Dict[Any, Any]] = None,
        loopback_retries: Optional[int] = None,
        gate: Optional[str] = None,
        then: Optional[Iterable[Any]] = None,
        stations: Optional[Iterable[Any]] = None,
        gate_handler: Optional[Callable[[List[Dict[str, Any]]], Dict[str, str]]] = None,
        name: Optional[str] = None,
        board_name: Optional[str] = None,
        board_username: Optional[str] = None,
        board_project: Optional[str] = None,
        model: Any = None,
        utility_model: Any = None,
        fallback_model: Any = None,
        max_steps: Optional[int] = None,
        max_duration: Optional[float] = None,
        maximize_throughput: Optional[bool] = None,
        house_rules: Optional[str] = None,
        local_test_strategy: Optional[str] = None,
        cloud_test_strategy: Optional[str] = None,
        environment: Optional[str] = None,
        worktree_scope: str = "ticket",
        max_worktrees: Optional[int] = None,
        max_threads: Optional[int] = None,
        station_trace: Optional[bool] = None,
        show_token_usage: Optional[bool] = None,
        budget_tokens: Optional[int] = None,
        lane_names: Optional[Dict[str, str]] = None,
        github: Optional[Dict[str, Any]] = None,
        jira: Optional[Dict[str, Any]] = None,
        splitter: Optional[Callable[[Dict[str, Any]], List[Dict[str, Any]]]] = None,
        spec_split_brief_file: Optional[str] = None,
        config: Optional[Dict[str, Any]] = None,
        fleet: Optional[Dict[str, Any]] = None,
        triggers: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        # Every config-panel field has a code equivalent here (the declaration
        # defaults); board-edited config in the project overrides operational
        # values at runtime. See _effective().
        # loopback_retries=None means "not pinned in code": the board-edited
        # project config supplies it, else the default 3.
        if lane is not None and pipeline:
            raise ValueError("a factory takes a pipeline (shortform) or a lane subflow (longform), not both")
        if lane is None and not pipeline:
            raise ValueError("a factory needs a pipeline=[...] (shortform) or lane=<subflow> (longform)")
        if lanes < 1:
            raise ValueError("lanes must be at least 1")
        if gate not in (None, "human"):
            raise ValueError("gate is 'human' or None — got %r" % (gate,))
        self.name = name or "factory"
        self.board_name = board_name
        self.board_username = board_username
        self.board_project = board_project
        self.model = model
        self.utility_model = utility_model
        self.fallback_model = fallback_model
        self.max_steps = max_steps
        self.max_duration = max_duration
        self.maximize_throughput = maximize_throughput
        self.house_rules = house_rules
        self.local_test_strategy = local_test_strategy
        self.cloud_test_strategy = cloud_test_strategy
        self.environment = environment
        self.worktree_scope = worktree_scope
        self.max_worktrees = max_worktrees
        self.max_threads = max_threads
        self.station_trace = station_trace
        self.show_token_usage = show_token_usage
        self.budget_tokens = budget_tokens
        self.lane_names = lane_names
        # Lane-transition triggers (the RECEIVE half of the node vocabulary):
        # a ticket arriving in / moving into one of these lanes is work for
        # this factory — the canvas's Listen nodes declare them.
        self._triggers = [t for t in (triggers or []) if isinstance(t, dict)]
        self.github = github
        self.jira = jira
        self.splitter = splitter
        self.spec_split_brief_file = spec_split_brief_file
        #: Fleet identity (id/system/execution/tags + policy flags). The
        #: builder default names it after the factory; the board panel /
        #: Fleet Manager enrollment may refine operational fields later.
        self.fleet = normalise_fleet_config(fleet, self.name)
        self._fleet_events = FleetEventLog()
        self._fleet_reported_seq = 0
        self._fleet_actions_seen: set = set()
        self._fleet_paused_cb: Optional[Callable[[], bool]] = None
        self._cross_dep_cache: Dict[str, Any] = {}
        # The token tally (the board footer's in/out): in-memory totals,
        # seeded from the persisted record on first use, written back on
        # every recorded run — see _record_token_usage.
        self._token_lock = threading.Lock()
        self._token_usage: Optional[Dict[str, int]] = None
        if config is None:  # the declaration file's CONFIG, when constructed there
            try:
                caller_globals = sys._getframe(1).f_globals
            except (ValueError, AttributeError):
                caller_globals = {}
            config = caller_globals.get("CONFIG") if isinstance(caller_globals.get("CONFIG"), dict) else None
        #: The declaration file's CONFIG (model bindings) — model names on
        #: this plant (`model=`, `utility_model=`, `fallback_model=`, a
        #: panel-edited name) resolve against it for every station.
        self._config = config
        self._wt_counts: Dict[str, int] = {}
        # Connection-cycle knobs (Circuitry: 20s doubling to a 5-minute cap).
        self._sleep: Callable[[float], None] = time.sleep
        self._conn_backoff_start = 20.0
        self._watcher_stop: Optional[threading.Event] = None
        self.board_spec = board
        self.project = project
        self.queue = queue
        self.manager = _resolve_manager(manager)
        self.lanes = lanes
        self.worktrees = worktrees
        self.lane_fn = lane
        self.pipeline_items = list(pipeline or [])
        self.then_items = list(then or [])
        self._loopback_retries_explicit = loopback_retries
        self.loopback_retries = loopback_retries if loopback_retries is not None else 3
        self._loopbacks_raw = loopbacks
        self.gate = gate
        self.gate_handler = gate_handler
        self._pipeline = [
            (station_key(item, resolve_station(item)), item) for item in self.pipeline_items
        ]
        keys = [key for key, _ in self._pipeline]
        if len(set(keys)) != len(keys):
            raise ValueError("pipeline station names must be unique: %s" % (keys,))
        self.loopbacks = _normalise_loopbacks(loopbacks, keys, self.loopback_retries)
        self._registry: Dict[str, Any] = {}
        for item in list(self.pipeline_items) + list(self.then_items) + list(stations or []):
            self._registry[station_key(item, resolve_station(item))] = item
        self._role_stations: Dict[str, Station] = {}
        self._board: Any = None
        self._board_server: Optional[BoardServer] = None
        self.board_url: Optional[str] = None
        self._root: Optional[Path] = None
        self._executor: Optional[ThreadPoolExecutor] = None
        self._lock = threading.Lock()
        self._active = 0
        self._pass_threads: List[threading.Thread] = []
        self._stop = threading.Event()
        self._running = False

    # -- declaration introspection (the writer's contract) ------------------

    def capabilities(self) -> Dict[str, Any]:
        """Startup capability inventory: what this plant's stations can
        actually use here (browser tooling today; the board agent's tool
        list is the natural extension). Surfaced in describe() and logged
        at start so a deployed plant never silently assumes a browser."""
        def _name(v: Any) -> str:
            return v if isinstance(v, str) else str(getattr(v, "name", type(v).__name__))
        return _probe_capabilities(models={
            "model": _name(self.model), "utility_model": _name(self.utility_model),
            "fallback_model": _name(self.fallback_model) if self.fallback_model else None,
        })

    def describe(self) -> Dict[str, Any]:
        return {
            "capabilities": self.capabilities(),
            "name": self.name,
            "board_name": self.board_name,
            "board_username": self.board_username,
            "board_project": self.board_project,
            "config": {
                "project": self.project, "model": self.model, "username": self.board_username,
                "utilityModel": self.utility_model, "fallbackModel": self.fallback_model,
                "modelOptions": self._load_config().get("modelOptions") or {},
                "maxSteps": self.max_steps, "maxDuration": self.max_duration,
                "loopbackRetries": self._loopback_retries_explicit,
                "maximizeThroughput": self.maximize_throughput,
                "houseRules": self.house_rules, "localTestStrategy": self.local_test_strategy,
                "cloudTestStrategy": self.cloud_test_strategy, "environment": self.environment,
                "worktreeScope": self.worktree_scope, "maxWorktrees": self.max_worktrees,
                "maxThreads": self.max_threads, "stationTrace": self.station_trace,
                "showTokenUsage": self.show_token_usage, "tokenUsage": self.token_usage(),
                "budget": {"cap": self.budget_tokens, "used": self._budget_used(),
                           "exceeded": self._budget_exceeded()},
                "laneNames": self.lane_names,
                "integrations": {"github": self.github, "jira": self.jira},
            },
            "fleet": dict(self.fleet),
            "board": self.board_spec if isinstance(self.board_spec, str) else type(self.board_spec).__name__,
            "project": self.project,
            "queue": self.queue,
            "lanes": self.lanes,
            "worktrees": self.worktrees,
            "pipeline": [key for key, _ in self._pipeline],
            "lane": getattr(self.lane_fn, "__name__", None) if self.lane_fn else None,
            "loopbacks": self.loopbacks,
            "gate": self.gate,
            "then": [station_key(i, resolve_station(i)) for i in self.then_items],
        }

    __repr__ = lambda self: "<factory %s lanes=%d>" % (self.name, self.lanes)  # noqa: E731

    # -- setup ---------------------------------------------------------------

    def _start(self) -> Any:
        if self._board is not None:
            return self._board
        root = Path(self.project).expanduser()
        if not root.is_absolute():
            root = (Path.cwd() / root).resolve()
        self._root = root
        board = self.board_spec
        if board is None:
            board = MemoryBoard()
        elif isinstance(board, str):
            if board == "local":
                board = SqliteBoard(root / ".circuitflow" / "board.sqlite3")
            elif board == "postgres":
                # Shared board for multi-plant deployments: the URL comes
                # from CIRCUITFLOW_BOARD_DATABASE_URL / DATABASE_URL.
                board = PostgresBoard()
            elif board in ("jira", "github"):
                raise CircuitFlowError(
                    "the %s board adapter is not shipped yet — use board='local' "
                    "or pass a custom board object with the board surface" % board
                )
            else:
                raise ValueError("unknown board %r (expected 'local', 'postgres', 'jira', 'github', None, or a board object)" % board)
        self._board = check_board(board)
        if self.worktrees:
            self._require_git()
        if self.github or self.jira:
            # Code-supplied integration config seeds the project config;
            # values already edited on the board panel win per key.
            cfg = BoardConfig(self._config_path())
            existing = cfg.integrations()
            merged = {
                "github": {**(self.github or {}), **(existing.get("github") or {})},
                "jira": {**(self.jira or {}), **(existing.get("jira") or {})},
            }
            if merged != existing:
                cfg.save({"integrations": merged})
        return self._board

    def _project_root(self) -> Path:
        if self._root is not None:
            return self._root
        root = Path(self.project).expanduser()
        if not root.is_absolute():
            root = (Path.cwd() / root).resolve()
        return root

    def _config_path(self) -> Path:
        return self._project_root() / ".circuitflow" / "config.json"

    def _load_config(self) -> Dict[str, Any]:
        return BoardConfig(self._config_path()).all()

    def _effective(self, panel_key: str, code_value: Any, default: Any = None) -> Any:
        """Board-edited config wins over the code declaration (operational settings)."""
        configured = self._load_config().get(panel_key)
        if configured is not None:
            return configured
        return code_value if code_value is not None else default

    # -- token tally ---------------------------------------------------------
    # Every model run the plant drives (stations, manager, line manager,
    # spec splits) adds its REAL reported usage to one cumulative count,
    # persisted as `tokenUsage` in the project config the served board
    # reads — so the footer survives restarts and the board panel's
    # `showTokenUsage` switch (code default: show_token_usage=) gates it.

    def token_usage(self) -> Dict[str, int]:
        """The cumulative tokens in/out this factory has spent."""
        with self._token_lock:
            if self._token_usage is None:
                try:
                    self._token_usage = BoardConfig(self._config_path()).token_usage()
                except Exception:
                    self._token_usage = {"input": 0, "output": 0}
            return dict(self._token_usage)

    def _budget_used(self) -> int:
        used = self.token_usage()
        return used["input"] + used["output"]

    def _budget_exceeded(self) -> bool:
        """Whether the spend ceiling declared with `budget_tokens=` is met.
        The tally is persisted, so the ceiling survives restarts; no cap
        means never exceeded."""
        if self.budget_tokens is None:
            return False
        return self._budget_used() >= int(self.budget_tokens)

    def _record_token_usage(self, usage: Any) -> Dict[str, int]:
        """Add one run's usage to the tally and persist it. A run with no
        reported usage (or zeros) changes nothing — no file write."""
        amounts = _usage_amounts(usage)
        if not amounts["input"] and not amounts["output"]:
            return self.token_usage()
        with self._token_lock:
            if self._token_usage is None:
                try:
                    self._token_usage = BoardConfig(self._config_path()).token_usage()
                except Exception:
                    self._token_usage = {"input": 0, "output": 0}
            self._token_usage = {"input": self._token_usage["input"] + amounts["input"],
                                 "output": self._token_usage["output"] + amounts["output"]}
            try:
                BoardConfig(self._config_path()).save({"tokenUsage": dict(self._token_usage)})
            except OSError:
                pass  # the in-memory tally still stands; the next run retries the write
            return dict(self._token_usage)

    def _effective_show_token_usage(self) -> bool:
        return self._effective("showTokenUsage", self.show_token_usage, False) is True

    _PICKER_KEYS = {"main": "model", "utility": "utilityModel", "fallback": "fallbackModel"}

    def _picker_model(self, picker: str) -> Any:
        """The effective model for one config-panel picker (main/utility/
        fallback), honoring the panel's per-picker modelOptions: a CLI
        sub-model + effort (`{cli, model, effort}` — the board panel's CLI
        selector, probed from the CLI itself) or a hosted effort. Returns
        a binding dict when options apply; `_resolved_model` builds it.
        """
        code_value = {"main": self.model, "utility": self.utility_model,
                      "fallback": self.fallback_model}[picker]
        value = self._effective(self._PICKER_KEYS[picker], code_value)
        opts = (self._load_config().get("modelOptions") or {}).get(picker)
        if not isinstance(opts, dict) or not opts:
            return value
        from .models.cli import DEFAULT_COMMANDS

        effort = str(opts["effort"]) if opts.get("effort") else None
        sub = str(opts["model"]) if opts.get("model") else None
        cli = str(opts["cli"]) if opts.get("cli") else None
        if cli or (isinstance(value, str) and value in DEFAULT_COMMANDS):
            binding: Dict[str, Any] = {"provider": "cli", "cli": cli or value}
            if sub:
                binding["model"] = sub
            if effort and effort != "off":
                binding["effort"] = effort
            return binding
        if effort and effort != "off":
            binding = {"model": sub or value}
            if opts.get("provider"):
                binding["provider"] = str(opts["provider"])
            if opts.get("base_url"):
                binding["base_url"] = str(opts["base_url"])
            binding["effort"] = effort
            return binding
        return sub or value

    def _effective_model(self) -> Any:
        return self._picker_model("main")

    def _resolved_model(self, value: Any) -> Any:
        """A model name -> the object it binds to, via this plant's CONFIG.

        Role-name stations have no user file of their own to resolve
        against, so the plant resolves once, here: `model="claude-code"`
        finds the declaration file's binding (Opus 5.5, high effort)
        for every station alike. Without a captured CONFIG the name
        travels as-is, exactly as before.
        """
        if isinstance(value, dict):
            # A panel-assembled binding (modelOptions): build it directly.
            from .models.registry import binding_model

            return binding_model(value)
        if not isinstance(value, str) or self._config is None:
            return value
        from .models.registry import resolve as _resolve_model

        return _resolve_model(value, {"CONFIG": self._config}, "the factory model")

    def _effective_max_steps(self) -> int:
        value = self._effective("maxSteps", self.max_steps)
        # The factory default (conceptual §4): 60 steps — the harness's own
        # 20 is the chat default, not the plant's.
        return int(value) if isinstance(value, (int, float)) else 60

    def _effective_max_duration(self) -> float:
        value = self._effective("maxDuration", self.max_duration)
        return float(value) if isinstance(value, (int, float)) else 60.0

    def _effective_lanes(self) -> int:
        cap = self._effective("maxThreads", self.max_threads)
        return min(self.lanes, int(cap)) if isinstance(cap, (int, float)) and cap >= 1 else self.lanes

    def _effective_max_worktrees(self) -> Optional[int]:
        value = self._effective("maxWorktrees", self.max_worktrees)
        return int(value) if isinstance(value, (int, float)) and value >= 1 else None

    def _free_lanes(self) -> int:
        with self._lock:
            free = self._effective_lanes() - self._active
            cap = self._effective_max_worktrees() if self.worktrees else None
            if cap is not None:
                free = min(free, max(0, cap - len(self._wt_counts)))
            return max(0, free)

    def _refresh_loopbacks(self) -> None:
        """Re-derive the loopback bound: board config overrides, else code, else 3.

        The declaration in code is the default; the config panel is the live
        override (the same precedence as board_name).
        """
        if self._loopbacks_raw is None:
            return
        configured = self._load_config().get("loopbackRetries")
        if isinstance(configured, int) and configured >= 1:
            bound = configured
        elif self._loopback_retries_explicit is not None:
            bound = self._loopback_retries_explicit
        else:
            bound = 3
        self.loopback_retries = bound
        keys = [key for key, _ in self._pipeline]
        self.loopbacks = _normalise_loopbacks(self._loopbacks_raw, keys, bound)

    def _require_git(self) -> None:
        result = subprocess.run(
            ["git", "-C", str(self._root), "rev-parse", "--is-inside-work-tree"],
            capture_output=True, text=True,
        )
        if result.returncode != 0 or result.stdout.strip() != "true":
            raise CircuitFlowError(
                "worktrees=True but %s is not a git working tree" % self._root
            )

    # -- station calling -----------------------------------------------------

    def _board_tools(self) -> List[Any]:
        """Read-only board investigation tools for sessions that work the board.

        One surface for every board-reading role — the manager session,
        stations, and the spec splitter all get these (Circuitry's
        factory.board/search/fetch parity):
        """
        board = self._board

        def board_search(query: str) -> List[Dict[str, Any]]:
            """Search the factory board by text (id/title/notes) or lane
            word (a state, list or kind such as 'triage' or 'spec').
            Returns ticket summaries."""
            needle = query.lower()
            return [{"id": t["id"], "title": t.get("title", ""), "state": t.get("state"),
                     "list": t.get("list", "")}
                    for t in board.list()
                    if needle in t["id"].lower() or needle in str(t.get("title", "")).lower()
                    or needle in str(t.get("notes", "")).lower()
                    or needle == str(t.get("state") or "").lower()
                    or needle == str(t.get("list") or "").lower()
                    or needle == str(t.get("kind") or "").lower()]

        def board_fetch(ticket_id: str) -> Dict[str, Any]:
            """Fetch one board ticket in full, trail included."""
            found = board.get(ticket_id)
            return found if found is not None else {"error": "no such ticket: %s" % ticket_id}

        def board_overview() -> Dict[str, Any]:
            """The board's state of play: every lane with its count and
            card summaries (id, title, state, parent, depends_on, order)."""
            lanes: Dict[str, List[Dict[str, Any]]] = {}
            for t in board.list():
                if t.get("declined"):
                    continue
                key = str(t.get("list") or t.get("state") or "queued")
                lanes.setdefault(key, []).append({
                    "id": t["id"], "title": t.get("title", ""), "state": t.get("state"),
                    "parent_id": t.get("parent_id"), "depends_on": t.get("depends_on") or [],
                    "order": t.get("order")})
            return {"lanes": {k: {"count": len(v), "tickets": v[:50]} for k, v in lanes.items()},
                    "total": sum(len(v) for v in lanes.values())}

        return [board_search, board_fetch, board_overview]

    def _triage_dependents(self, dead_id: str) -> None:
        """The dead lane's aftermath: transitive dependents triage with the blocker named."""
        board = self._board
        seen = {dead_id}
        changed = True
        while changed:
            changed = False
            for ticket in board.list("queued"):
                if ticket["id"] in seen:
                    continue
                blockers = [d for d in _deps_of(ticket) if d in seen]
                if blockers:
                    board.update(ticket["id"], state="triage", trail={
                        "event": "triage",
                        "reason": "Maker blocker %s triaged — dependent triaged with it" % blockers[0],
                        "at": time.time()})
                    seen.add(ticket["id"])
                    changed = True

    def _classify_roadblock_model(self, ticket: Dict[str, Any], reason: str) -> Optional[Dict[str, Any]]:
        """Utility-model roadblock classification (bench-gated): one
        harness session, one `classify` verdict. None on any failure —
        the deterministic classifier is the floor."""
        try:
            model = _ManagerSession(self)._model()
            if model is None:
                return None
            submitted: Dict[str, Any] = {}

            def classify(**kwargs: Any) -> str:
                if not submitted:
                    submitted.update(kwargs)
                return "Verdict received. End your reply now."

            def target(work: Dict[str, Any]) -> Dict[str, Any]:
                return work

            tools = [define_tool(classify, name="classify",
                                 description="Submit the roadblock verdict in ONE call.",
                                 parameters=_CLASSIFY_SCHEMA)]
            supplied = _project_text(self._project_root(), "manager", "line-manager.md")
            runner = _harness(model=model, brief=supplied if supplied else LINE_MANAGER_BRIEF,
                              context="Call classify ONCE with your verdict, then call complete.",
                              tools=tools, exits=["complete"],
                              project=str(self._root))(target)
            result = runner({"turn": "Ticket: %s\nRoadblock: %s" % (ticket.get("title", ticket["id"]), reason)})
            self._record_token_usage(result.get("usage") if isinstance(result, dict) else None)
            return _verdict_from_classify_payload(submitted)
        except Exception:
            return None

    def _split_spec(self, spec: Dict[str, Any]) -> List[str]:
        """File an approved spec's jobs to Backlog (the split, minimal default).

        The default splitter files the spec as one job serving it; a custom
        `splitter=` callable (the model-backed split) returns the drafts.
        """
        if self.splitter is not None:
            drafts = self.splitter(dict(spec)) or []
        else:
            drafts = [{"title": spec.get("title", ""), "notes": spec.get("notes", "")}]
        return self._file_split_drafts(spec, drafts)

    def _file_split_drafts(self, spec: Dict[str, Any], drafts: List[Dict[str, Any]]) -> List[str]:
        """File split drafts to Backlog as children of the spec, in order.

        A draft's explicit `depends_on` wins — entries name a sibling by
        draft id, title, or 1-based position; a draft with no `depends_on`
        key chains onto the job before it. Titles already filed from this
        spec are skipped (repeating a split is safe), and filed jobs take
        the next `order` stamps at the foot of Backlog.
        """
        existing = [t for t in self._board.list()
                    if str(t.get("parent_id") or "") == str(spec["id"])]
        by_title = {t.get("title"): t["id"] for t in existing}
        backlog_orders = [t["order"] for t in self._board.list()
                          if str(t.get("list") or "").lower() == "backlog"
                          and isinstance(t.get("order"), (int, float))
                          and not isinstance(t.get("order"), bool)]
        base_order = (max(backlog_orders) + 1) if backlog_orders else 0
        filed: List[str] = []
        by_ref: Dict[str, str] = {}
        previous: Optional[str] = None
        for i, draft in enumerate(drafts):
            title = draft.get("title") or spec.get("title", "")
            ticket_id = str(draft.get("id") or "%s-%d" % (spec["id"], i + 1))
            if title in by_title:
                existing_id = by_title[title]
                by_ref[title] = existing_id
                by_ref[str(i + 1)] = existing_id
                by_ref[ticket_id] = existing_id
                previous = existing_id
                continue
            if self._board.get(ticket_id) is not None:
                ticket_id = "%s-%s" % (ticket_id, uuid.uuid4().hex[:4])
            raw_deps = draft.get("depends_on", None)
            if raw_deps is None:
                raw_deps = [previous] if previous else []
            deps: List[str] = []
            for ref in raw_deps or []:
                resolved = by_ref.get(str(ref))
                if resolved is None and isinstance(ref, int) and 1 <= ref <= len(filed):
                    resolved = filed[ref - 1]
                if resolved and resolved not in deps:
                    deps.append(resolved)
            self._board.add({
                "id": ticket_id,
                "title": title,
                "kind": "ticket", "list": "Backlog", "state": "queued",
                "status": spec.get("status"), "labels": list(spec.get("labels") or []),
                "lands_as": spec.get("lands_as") or spec.get("landsAs"),
                "priority": spec.get("priority"), "parent_id": spec["id"],
                "depends_on": deps, "order": base_order + len(filed),
                "notes": draft.get("notes", ""),
            })
            by_ref[title] = ticket_id
            by_ref[str(i + 1)] = ticket_id
            by_ref[ticket_id] = ticket_id
            filed.append(ticket_id)
            previous = ticket_id
        return filed

    def run_spec_split(self, spec_id: str) -> List[str]:
        """The board's "Create backlog tickets" run, on demand.

        A custom `splitter=` supplies the drafts; otherwise the plant's
        model plans the split (one model call, JSON jobs out). Jobs file
        to Backlog as children of the spec — the gate path's filing, at
        human request, with nothing scheduled.
        """
        spec = self._board.get(spec_id) if self._board else None
        if spec is None:
            raise KeyError("no such ticket: %r" % spec_id)
        if self.splitter is not None:
            filed = self._file_split_drafts(spec, self.splitter(dict(spec)) or [])
        else:
            filed = self._model_spec_split(spec)  # files its own drafts (harness tool or one-shot)
        if filed:
            _log.info("spec split %s filed %d backlog jobs", spec_id, len(filed))
            self._board.update(spec_id, trail={"event": "spec-split", "filed": list(filed),
                                               "via": "served-board"})
        return filed

    def _split_brief_text(self) -> str:
        """The split brief: an explicit file, else `<project>/briefs/spec-split.md`
        when the project carries one (the stations' convention), else the
        built-in `SPEC_SPLIT_BRIEF`."""
        if self.spec_split_brief_file:
            path = Path(self.spec_split_brief_file).expanduser()
            if not path.is_absolute():
                path = self._project_root() / path
            if not path.is_file():
                raise CircuitFlowError("spec split brief file not found: %s" % path)
            text = path.read_text(encoding="utf-8", errors="replace").strip()
            if not text:
                raise CircuitFlowError("spec split brief file is empty: %s" % path)
            return text
        conventional = self._project_root() / "briefs" / "spec-split.md"
        if conventional.is_file():
            text = conventional.read_text(encoding="utf-8", errors="replace").strip()
            if text:
                return text
        return SPEC_SPLIT_BRIEF

    def _model_spec_split(self, spec: Dict[str, Any]) -> List[str]:
        """Plan a spec into coarse backlog jobs with the plant's model; returns filed ids.

        Tool-capable models run as a harness session (Circuitry's shape:
        board reads, one `split` call, then complete). Delegated CLI
        models cannot call our tools — they run one-shot and reply with
        JSON jobs, the same limitation Circuitry answers with its MCP
        server (the lib has no MCP server yet)."""
        model = self._resolved_model(
            self._picker_model("utility") or self._effective_model())
        if isinstance(model, str):
            from .models.registry import resolve as _resolve_model
            model = _resolve_model(model, {"CONFIG": self._config or {}}, "the spec split")
        if model is None:
            raise CircuitFlowError("spec split needs a model: name one with model=/utility_model=")
        if getattr(model, "supports_tools", True):
            return self._harness_spec_split(spec, model)
        return self._oneshot_spec_split(spec, model)

    def _harness_spec_split(self, spec: Dict[str, Any], model: Any) -> List[str]:
        filed: List[str] = []
        called = {"split": False}

        def split(jobs: List[Dict[str, Any]]) -> Dict[str, Any]:
            """File the split: break the spec into ordered backlog jobs.

            jobs: list of {title, notes, depends_on} — depends_on entries are
            1-based positions in this array, sibling titles, or ticket ids.
            """
            drafts = []
            for job in jobs or []:
                if not isinstance(job, dict):
                    continue
                draft = dict(job)
                if "depends_on" not in draft:
                    draft["depends_on"] = []  # explicit chains only, like Circuitry's factory.split
                drafts.append(draft)
            called["split"] = True
            new = self._file_split_drafts(spec, drafts[:12])
            filed.extend(new)
            return {"filed": list(filed)}

        def create(title: str, notes: str = "", depends_on: Optional[List[Any]] = None) -> Dict[str, Any]:
            """File ONE additional backlog ticket for this spec."""
            called["split"] = True
            new = self._file_split_drafts(
                spec, [{"title": title, "notes": notes, "depends_on": list(depends_on or [])}])
            filed.extend(new)
            return {"filed": list(new)}

        def target(work: Dict[str, Any]) -> Dict[str, Any]:
            return work

        runner = _harness(model=model, brief=self._split_brief_text(),
                          context=SPEC_SPLIT_INSTRUCTIONS,
                          tools=self._board_tools() + [split, create],
                          exits=["complete"], project=str(self._project_root()))(target)
        result = runner({"spec_id": spec["id"], "title": spec.get("title", ""),
                "notes": spec.get("notes") or "",
                "instruction": "Read the board, plan the split, call split once, then complete."})
        self._record_token_usage(result.get("usage") if isinstance(result, dict) else None)
        if not called["split"]:
            raise CircuitFlowError(
                "spec split session ended without calling split (the model filed nothing)")
        return filed

    def _oneshot_spec_split(self, spec: Dict[str, Any], model: Any) -> List[str]:
        """The delegated-CLI path: one completion, JSON jobs out, filed here."""
        everyone = [t for t in self._board.list() if t["id"] != spec["id"]]
        spec_lines = ["- [%s] %s — %s" % (t["id"], t.get("title", ""),
                                          str(t.get("notes") or "")[:160].replace("\n", " "))
                      for t in everyone
                      if t.get("kind") == "spec" or str(t.get("list") or "").lower() == "specs"][:10]
        backlog_titles = [str(t.get("title", "")) for t in everyone
                          if str(t.get("list") or "").lower() == "backlog"][:40]
        other_lines = ["- [%s] %s (%s)" % (t["id"], t.get("title", ""),
                                           t.get("list") or t.get("state", ""))
                       for t in everyone[:40]]
        digest = "\n".join(
            part for part in [
                ("SPECS:\n" + "\n".join(spec_lines)) if spec_lines else "",
                ("BACKLOG TITLES (already filed — do not duplicate):\n" + ", ".join(backlog_titles))
                if backlog_titles else "",
                ("OTHER TICKETS:\n" + "\n".join(other_lines)) if other_lines else "",
            ] if part)
        brief = self._split_brief_text()
        turn = ("THE SPEC (%s): %s\n%s\n\nTHE BOARD (context):\n%s"
                % (spec["id"], spec.get("title", ""), spec.get("notes") or "(no notes)",
                   digest or "(empty apart from this spec)"))
        reply = model.complete([{"role": "system", "content": brief},
                                {"role": "user", "content": turn}])
        self._record_token_usage(getattr(reply, "usage", None))
        text = (reply.text or "").strip()
        start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
        if start < 0:
            raise CircuitFlowError("spec split returned no JSON jobs: %r" % text[:200])
        try:
            parsed = json.loads(text[start:])
        except ValueError as exc:
            raise CircuitFlowError("spec split returned unparseable JSON: %s" % exc) from exc
        jobs = parsed.get("jobs") if isinstance(parsed, dict) else parsed
        if not isinstance(jobs, list):
            raise CircuitFlowError("spec split returned no jobs list: %r" % text[:200])
        drafts = [j for j in jobs if isinstance(j, dict) and str(j.get("title") or "").strip()]
        return self._file_split_drafts(spec, drafts[:12])

    def _call_station_once(self, item: Any, work: Dict[str, Any], project: Path,
                           model_override: Any = None) -> Dict[str, Any]:
        if isinstance(item, Station):
            result = item(work, project=project, brief_root=self._project_root(),
                        model=self._resolved_model(model_override or self._effective_model()),
                        max_steps=self._effective_max_steps(), max_duration=self._effective_max_duration(),
                        extra_tools=self._board_tools())
        elif isinstance(item, str):
            station_obj = self._role_stations.get(item)
            if station_obj is None:
                station_obj = make_station(item)
                self._role_stations[item] = station_obj
            result = station_obj(work, project=project, brief_root=self._project_root(),
                               model=self._resolved_model(model_override or self._effective_model()),
                                max_steps=self._effective_max_steps(),
                                max_duration=self._effective_max_duration(),
                                extra_tools=self._board_tools())
        else:
            result = item(work)
            if not isinstance(result, dict):
                result = {"exit": "complete", "result": result}
        # TOKEN TALLY: a station result's reserved `usage` (stripped from
        # the envelope by merge_station_result) is the plant's to count.
        self._record_token_usage(result.get("usage") if isinstance(result, dict) else None)
        return result

    def _stopped(self) -> bool:
        return self._stop.is_set() or (self._watcher_stop is not None and self._watcher_stop.is_set())

    def _mark_connection(self, work: Dict[str, Any], reason: str) -> None:
        ticket_id = work.get("id") or (work.get("ticket") or {}).get("id")
        if not ticket_id:
            return
        _log.warning("connection issue on %s: %s", ticket_id, reason[:300])
        try:
            self._board.update(str(ticket_id), connection_issue={"reason": reason[:200], "at": time.time()})
        except Exception:
            pass

    def _clear_connection(self, work: Dict[str, Any]) -> None:
        ticket_id = work.get("id") or (work.get("ticket") or {}).get("id")
        if not ticket_id:
            return
        try:
            if (self._board.get(str(ticket_id)) or {}).get("connection_issue"):
                self._board.update(str(ticket_id), connection_issue=None)
        except Exception:
            pass

    def _call_station_item(self, item: Any, work: Dict[str, Any], project: Path) -> Dict[str, Any]:
        # Test strategy folds only into the judging stations (Validate/Review/
        # VisualQA) — Plan and Build never see it (conceptual §4).
        role = item.role if isinstance(item, Station) else item if isinstance(item, str) else getattr(item, "__name__", None)
        if role not in ("validate", "review", "visualqa") and "test_strategy" in work:
            work = {k: v for k, v in work.items() if k != "test_strategy"}
        self._clear_connection(work)
        fallback = self._picker_model("fallback")
        quirk_retried = False
        attempt = 1
        model_override: Any = None
        while True:
            try:
                result = self._call_station_once(item, work, project, model_override=model_override)
            except Exception as exc:
                if _is_infra_failure(exc):
                    # THE CONNECTION CYCLE: could not reach a model (network,
                    # provider outage, no credits/subscription). The ticket
                    # rides the cycle — marked on the board, never filed —
                    # retrying main↔fallback with capped backoff until the
                    # connection returns or the plant stops. An overnight
                    # outage must not leave the weekend's tickets triaged.
                    self._mark_connection(work, str(exc))
                    backoff = self._conn_backoff_start
                    while not self._stopped():
                        waited = 0.0
                        while waited < backoff and not self._stopped():
                            step = min(1.0, backoff - waited)
                            self._sleep(step)
                            waited += step
                        if self._stopped():
                            break
                        attempt += 1
                        model_override = fallback if (fallback and attempt % 2 == 1) else None
                        try:
                            result = self._call_station_once(item, work, project, model_override=model_override)
                            break
                        except Exception as retry_exc:
                            if not _is_infra_failure(retry_exc):
                                self._clear_connection(work)
                                raise
                            self._mark_connection(work, str(retry_exc))
                            backoff = min(backoff * 2, 300.0)
                    if self._stopped():
                        self._clear_connection(work)
                        raise _PlantStopped(str(exc))
                    self._clear_connection(work)
                    if str(result.get("exit", "complete")) == "error" and not quirk_retried:
                        quirk_retried = True
                        model_override = fallback or None
                        continue
                    return result
                # Model quirk (no-exit, empty reply, step limit…): ONE retry
                # on the fallback model when configured, else the same model.
                if quirk_retried:
                    raise
                quirk_retried = True
                model_override = fallback or None
                continue
            if str(result.get("exit", "complete")) == "error" and not quirk_retried:
                quirk_retried = True
                model_override = fallback or None
                continue
            return result

    def _call_station_by_name(self, name: str, work: Dict[str, Any], project: Path,
                              ensure_worktree: Optional[Any] = None) -> Dict[str, Any]:
        item = self._registry.get(name)
        resolved = item if item is not None else name
        role = resolved.role if isinstance(resolved, Station) else resolved if isinstance(resolved, str) else name
        if ensure_worktree is not None and role == "build":
            project = ensure_worktree()
        if item is not None:
            return self._call_station_item(item, work, project)
        if name in ROLES:
            return self._call_station_item(name, work, project)
        raise AttributeError("no station named %r in this factory (pipeline: %s)" % (name, sorted(self._registry)))

    @staticmethod
    def _merge(envelope: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
        merged = dict(envelope)
        for key, value in result.items():
            if key not in _ENTRY_RESERVED:
                merged[key] = value
        merged["trail"] = list(envelope.get("trail") or [])
        return merged

    # -- the lane: one ticket, end to end -------------------------------------

    def _run_pipeline(self, envelope: Dict[str, Any], project: Path,
                      ensure_worktree: Optional[Any] = None) -> Dict[str, Any]:
        keys = [key for key, _ in self._pipeline]
        index = {key: i for i, key in enumerate(keys)}
        attempts: Dict[str, int] = {}
        i = 0
        # A board dispatch ("Send to station") enters the walk at its
        # station; the marker is consumed here, once.
        dispatch = envelope.get("dispatch") if isinstance(envelope.get("dispatch"), dict) else {}
        start_station = dispatch.get("station")
        if isinstance(start_station, str) and start_station in index:
            i = index[start_station]
        current = {k: v for k, v in envelope.items() if k != "dispatch"}
        while i < len(self._pipeline):
            key, item = self._pipeline[i]
            # Incoming snapshot: a send_back routes a copy of the INCOMING
            # envelope to the fail target (conceptual §2.1), findings riding
            # the trail rather than this station's artifact.
            incoming = dict(current, trail=list(current.get("trail") or []),
                            artifacts=dict(current.get("artifacts") or {}))
            work = dict(incoming)
            artifacts = {k: dict(v) for k, v in (incoming.get("artifacts") or {}).items()}
            work["artifacts"] = artifacts
            plan_artifact = artifacts.get("plan") or {}
            if key == "build" and plan_artifact:
                work["plan_for_build"] = plan_artifact.get("for_build", plan_artifact)
            if key in ("validate", "review") and plan_artifact:
                work["plan_for_check"] = plan_artifact.get("for_check", plan_artifact)
            if key in ("review", "visualqa") and not self.capabilities()["visual_review_available"]:
                work["visual_note"] = (
                    "No browser tooling in this plant (capability probe: no station browser grant "
                    "and/or no chromium/playwright installed). If this ticket has no visual surface, "
                    "complete stating so — do not give up for lack of a browser.")
            prior = [e for e in incoming.get("trail") or []
                     if isinstance(e, dict) and e.get("station") == key]
            if prior:
                last = prior[-1]
                work["memory"] = "Last pass here: exited %s — %s" % (
                    last.get("exit", ""), last.get("summary") or last.get("findings") or last.get("reason") or "")
            # The worktree opens only when the work needs it: at first Build
            # (Plan researches in the main checkout; conceptual §2 rule 4).
            role_name = item.role if isinstance(item, Station) else item if isinstance(item, str) else getattr(item, "__name__", None)
            if ensure_worktree is not None and role_name == "build":
                project = ensure_worktree()
            result = self._call_station_item(item, work, project)
            exit_name = str(result.get("exit", "complete"))
            trail_entry = {
                "station": key, "exit": exit_name, "at": time.time(),
                "summary": result.get("summary", ""),
                "findings": result.get("findings", ""),
                "reason": result.get("reason", ""),
                "attempts": dict(attempts),
            }
            current = self._merge(work, result)
            current["trail"] = list(work.get("trail") or []) + [trail_entry]
            current["attempts"] = dict(attempts)
            new_artifacts = dict(artifacts)
            new_artifacts[key] = {"status": exit_name,
                                  **{k: v for k, v in result.items() if k not in _ENTRY_RESERVED}}
            current["artifacts"] = new_artifacts
            # THE LEASE (parity): Plan's file map stamps the ticket lease;
            # Build's exit is audited against it (shared-checkout safety).
            if key == "plan" and exit_name in ("complete", "notify", "attach", "file_ticket"):
                lease_files = list(result.get("files") or [])
                for_b = result.get("for_build")
                if isinstance(for_b, dict):
                    lease_files += list(for_b.get("files") or [])
                if lease_files:
                    current["lease"] = lease_files
                    try:
                        self._board.update(current["id"], lease=list(lease_files))
                    except Exception:
                        pass
            if key == "build" and exit_name == "complete":
                lease_files = list(plan_artifact.get("files") or [])
                for_b = plan_artifact.get("for_build")
                if isinstance(for_b, dict):
                    lease_files += list(for_b.get("files") or [])
                if not lease_files:
                    lease_files = list(incoming.get("lease") or [])
                if not lease_files:
                    # Fallback: the spec ledger's footprint from earlier tickets.
                    owner = _ledger_owner(self._board, incoming)
                    lease_files = [e["file"] for e in (owner or {}).get("ledger") or []
                                   if isinstance(e, dict) and e.get("kind") == "file" and e.get("file")]
                    if lease_files:
                        # Persist the fallback lease so it is visible/auditable on the ticket.
                        try:
                            if not (self._board.get(current["id"]) or {}).get("lease"):
                                self._board.update(current["id"], lease=list(lease_files))
                        except Exception:
                            pass
                touched = list(dict.fromkeys([*(result.get("files") or []), *_git_changed_files(project)]))
                outside = [f for f in touched if f not in lease_files] if lease_files else []
                if outside:
                    try:
                        self._board.update(current["id"], trail={
                            "event": "lease-violation", "station": "manager",
                            "text": "[lease] Build touched files outside Plan's lease (shared checkout): %s. "
                                    "Named here so parallel lanes can see the footprint." % ", ".join(outside),
                            "at": time.time()})
                    except Exception:
                        pass
            if exit_name == "complete" or exit_name in ("notify", "attach", "file_ticket"):
                if exit_name == "file_ticket" and result.get("title"):
                    self._board.add({
                        "id": "%s-filed-%s" % (current.get("id", "ticket"), uuid.uuid4().hex[:8]),
                        "title": result.get("title"), "status": (self.queue or {}).get("status"),
                        "labels": list((current.get("ticket") or {}).get("labels") or []),
                        "body": result.get("body", ""),
                    })
                if exit_name == "attach":
                    current["attachments"] = list(current.get("attachments") or []) + [dict(result)]
                i += 1
                continue
            if exit_name == "send_back":
                edge = self.loopbacks.get(key)
                findings = str(result.get("findings", "") or "")
                if edge is None:
                    return {"status": "triage", "envelope": current,
                            "reason": "send_back from %r has no loopback edge; findings: %s" % (key, findings)}
                edge_key = "%s->%s" % (key, edge["to"])
                attempts[edge_key] = attempts.get(edge_key, 0) + 1
                # Route the INCOMING envelope to the fail target (§2.1): the
                # failing station's artifact stays on its trail row only.
                current = dict(incoming, trail=list(incoming.get("trail") or []) + [trail_entry],
                               artifacts=dict(incoming.get("artifacts") or {}))
                current["attempts"] = dict(attempts)
                current["findings"] = findings
                if attempts[edge_key] > edge["retries"]:
                    return {"status": "triage", "envelope": current,
                            "reason": "loopback %s exhausted after %d attempt(s); last findings: %s"
                                     % (edge_key, attempts[edge_key], findings)}
                i = index[edge["to"]]
                continue
            if exit_name == "give_up":
                return {"status": "triage", "envelope": current,
                        "reason": "%s gave up: %s" % (key, result.get("reason", ""))}
            if exit_name == "error":
                return {"status": "triage", "envelope": current,
                        "reason": "%s error: %s" % (key, result.get("message") or result.get("reason", ""))}
            if exit_name == "review":
                # The canvas's Send for Review station: the walk is finished,
                # but the ticket parks for a peer's grant, not for this
                # factory's gate. _run_ticket turns this into the park.
                return {"status": "review", "envelope": current,
                        "review": result.get("review") if isinstance(result.get("review"), dict) else {},
                        "reason": ""}
            if exit_name == "route":
                # The canvas's Route-to-lane station: the move signal the plant
                # acts on (as review parks) — _run_ticket moves the ticket onto
                # the named lane and ends the pass there.
                target = result.get("route") if isinstance(result.get("route"), dict) else {}
                lane = str(target.get("to_list") or "")
                if not lane:
                    return {"status": "triage", "envelope": current,
                            "reason": "route exit from %r names no lane" % key}
                return {"status": "routed", "envelope": current, "lane": lane, "reason": ""}
            return {"status": "triage", "envelope": current,
                    "reason": "%s ended with unsupported exit %r" % (key, exit_name)}
        return {"status": "complete", "envelope": current, "reason": ""}

    def _call_lane_fn(self, envelope: Dict[str, Any], project: Path,
                      ensure_worktree: Optional[Any] = None) -> Dict[str, Any]:
        lane = {
            "factory": self,
            "project": project,
            "call_station": lambda name: (lambda work: self._call_station_by_name(name, work, project, ensure_worktree)),
        }
        token = _current_lane.set(lane)
        try:
            try:
                params = [p for p in inspect.signature(self.lane_fn).parameters.values()
                          if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)]
            except (TypeError, ValueError):
                params = [None]
            if len(params) >= 2:
                result = self.lane_fn(envelope, StationsProxy())
            else:
                result = self.lane_fn(envelope)
        finally:
            _current_lane.reset(token)
        if isinstance(result, dict):
            return result
        return {"exit": "complete", "result": result}

    def _run_lane(self, envelope: Dict[str, Any], project: Path,
                  ensure_worktree: Optional[Any] = None) -> Dict[str, Any]:
        if self.lane_fn is not None:
            result = self._call_lane_fn(envelope, project, ensure_worktree)
            exit_name = str(result.get("exit", "complete"))
            merged = self._merge(envelope, result)
            # A body that threads its own trail (generated longform/LangGraph
            # merge per station) keeps it; the lane entry rides on top.
            body_trail = result.get("trail") if isinstance(result.get("trail"), list) else []
            base_trail = body_trail if len(body_trail) >= len(envelope.get("trail") or []) else list(envelope.get("trail") or [])
            merged["trail"] = list(base_trail) + [{
                "station": self.name, "exit": exit_name,
                "summary": result.get("summary", ""), "findings": result.get("findings", "")} ]
            if exit_name == "complete" or exit_name in ("notify", "attach", "file_ticket"):
                return {"status": "complete", "envelope": merged, "reason": ""}
            if exit_name == "review":
                # The canvas's Send for Review station: the walk finished,
                # but the ticket parks for a peer's grant, not for this
                # factory's gate. _run_ticket turns this into the park.
                return {"status": "review", "envelope": merged,
                        "review": result.get("review") if isinstance(result.get("review"), dict) else {},
                        "reason": ""}
            if exit_name == "give_up":
                return {"status": "triage", "envelope": merged,
                        "reason": "lane gave up: %s" % result.get("reason", "")}
            return {"status": "triage", "envelope": merged,
                    "reason": "lane returned exit %r (a longform body routes its own loop-backs)" % exit_name}
        return self._run_pipeline(envelope, project, ensure_worktree)

    # -- worktrees --------------------------------------------------------------

    def _worktree_scope(self) -> str:
        value = self._effective("worktreeScope", self.worktree_scope, "ticket")
        return value if value in ("ticket", "spec", "release") else "ticket"

    def _worktree_key(self, ticket: Dict[str, Any], pass_id: str, decision: Any = None) -> str:
        # The manager's decision rides the claim; the factory honours it.
        if isinstance(decision, dict):
            if decision.get("scope") == "release":
                return pass_id
            if decision.get("key"):
                return str(decision["key"])
        scope = self._worktree_scope()
        if scope == "release":
            return pass_id
        if scope == "spec":
            return str(ticket.get("parent_id") or ticket.get("parentId") or ticket.get("parent") or ticket["id"])
        return str(ticket["id"])

    def _make_worktree(self, ticket: Dict[str, Any], key: str) -> Path:
        slug = re.sub(r"[^a-z0-9]+", "-", str(ticket.get("title", "")).lower()).strip("-")[:40]
        safe_key = re.sub(r"[^A-Za-z0-9._-]+", "-", key)
        dest = self._root / ".circuitflow" / "worktrees" / safe_key
        with self._lock:
            if str(dest) in self._wt_counts:
                self._wt_counts[str(dest)] += 1
                return dest
            self._wt_counts[str(dest)] = 1
        if dest.exists():
            return dest
        branch = "factory/%s%s" % (key, ("-" + slug) if slug else "")
        # Reuse-or-create: a kept branch from an earlier pass (tree removed,
        # branch retained) reattaches without -b instead of failing.
        exists = subprocess.run(
            ["git", "-C", str(self._root), "rev-parse", "--verify", "--quiet", "refs/heads/%s" % branch],
            capture_output=True, text=True,
        ).returncode == 0
        add = (["git", "-C", str(self._root), "worktree", "add", str(dest), branch] if exists else
               ["git", "-C", str(self._root), "worktree", "add", "-b", branch, str(dest), "HEAD"])
        result = subprocess.run(add, capture_output=True, text=True)
        if result.returncode != 0:
            with self._lock:
                self._wt_counts.pop(str(dest), None)
            raise CircuitFlowError("git worktree add failed for %s: %s" % (ticket["id"], result.stderr.strip()))
        self._onboard_worktree(dest)
        return dest

    def _onboard_worktree(self, dest: Path) -> None:
        """Materialize the main checkout's untracked state into a fresh tree.

        Mirror of Circuitry's worktree onboarding: enumerate collapsed
        untracked + ignored entries (`git ls-files --others --directory`),
        then copy-on-write clone them (APFS `cp -Rc`, Linux reflink) so
        node_modules/.env/caches are instantly there as REAL files — never
        a top-level symlink (bundlers reject those), never a byte copy on
        CoW filesystems. Best-effort: a failure leaves a usable tree.
        """
        entries: List[str] = []
        for args in (["--others", "--directory", "--exclude-standard"],
                     ["--others", "--ignored", "--directory", "--exclude-standard"]):
            try:
                out = subprocess.run(
                    ["git", "-C", str(self._root), "ls-files", *args, "-z"],
                    capture_output=True, timeout=30,
                ).stdout.decode("utf-8", "ignore")
            except (OSError, subprocess.TimeoutExpired):
                return
            for rel in out.split("\0"):
                rel = rel.strip()
                if rel and rel not in entries:
                    entries.append(rel)
        for rel in entries:
            if rel.startswith((".worktrees/", ".circuitflow/")):
                continue
            source = self._root / rel
            target = dest / rel
            if target.exists() or not source.exists():
                continue
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                if sys.platform == "darwin":
                    subprocess.run(["cp", "-Rc", str(source), str(target)], timeout=180, check=True)
                elif sys.platform.startswith("linux"):
                    done = subprocess.run(["cp", "-a", "--reflink=auto", str(source), str(target)], timeout=180)
                    if done.returncode != 0:
                        self._copy_entry(source, target)
                else:
                    self._copy_entry(source, target)
            except (OSError, subprocess.SubprocessError):
                continue

    @staticmethod
    def _copy_entry(source: Path, target: Path) -> None:
        if source.is_dir() and not source.is_symlink():
            shutil.copytree(source, target, symlinks=True)
        else:
            shutil.copy2(source, target, follow_symlinks=False)

    def _release_worktree(self, dest: Path) -> None:
        with self._lock:
            remaining = self._wt_counts.get(str(dest), 0) - 1
            if remaining > 0:
                self._wt_counts[str(dest)] = remaining
                return
            self._wt_counts.pop(str(dest), None)
        # Never delete a dirty tree: uncommitted work is preserved for a human
        # (conceptual standing rule) — the branch and tree stay put.
        if dest.exists():
            dirty = subprocess.run(
                ["git", "-C", str(dest), "status", "--porcelain"],
                capture_output=True, text=True,
            )
            if dirty.stdout.strip():
                return
        subprocess.run(
            ["git", "-C", str(self._root), "worktree", "remove", "--force", str(dest)],
            capture_output=True, text=True,
        )

    # -- one ticket, in a lane thread --------------------------------------------

    def _run_ticket(self, ticket: Dict[str, Any], pass_id: str) -> Dict[str, Any]:
        board = self._board
        with self._lock:
            self._active += 1
        worktree: Optional[Path] = None
        try:
            envelope: Dict[str, Any] = {
                **ticket,
                "ticket": dict(ticket),
                "trail": list(ticket.get("trail") or []),
                "attempts": {},
                "findings": None,
                "pass_id": pass_id,
                "spec_ledger": _render_ledger_slice((_ledger_owner(board, ticket) or {}).get("ledger")),
                "capabilities": self.capabilities(),
            }
            board_cfg = self._load_config()
            rules = board_cfg.get("houseRules") or self.house_rules
            if rules:
                envelope["house_rules"] = rules
            cloud = self._effective("environment", self.environment, "local") == "cloud"
            strategy = ((board_cfg.get("cloudTestStrategy") or self.cloud_test_strategy) if cloud
                        else (board_cfg.get("localTestStrategy") or self.local_test_strategy))
            if strategy:
                envelope["test_strategy"] = strategy
            project = self._root
            _decision = ticket.get("worktree_decision")
            shared_tree = (isinstance(_decision, dict) and _decision.get("scope") in ("spec", "release")) or (
                _decision is None and self._worktree_scope() != "ticket")

            def ensure_worktree() -> Path:
                # Lazy: the tree opens only when a station needs to build in
                # it (first Build) — research and read-only walks never pay
                # for (or pollute) a tree. Whether a tree exists at all, and
                # which key it is shared under, is the manager's decision
                # stamped on the claim (False = work in the main checkout).
                nonlocal worktree, project
                decision = ticket.get("worktree_decision", None)
                if decision is False:
                    return project
                if worktree is None:
                    worktree = self._make_worktree(ticket, self._worktree_key(ticket, pass_id, decision))
                    project = worktree
                    board.update(ticket["id"], worktree=str(worktree))
                return project

            outcome = self._run_lane(envelope, project, ensure_worktree if self.worktrees else None)
            final = outcome["envelope"]
            try:
                _stamp_spec_ledger(board, ticket, final, outcome.get("reason", ""), root=self._root)
            except Exception:
                pass  # the ledger must never stop the plant
            # A station that exits "review" (the canvas's Send for Review
            # node) parks the pass for EXTERNAL approval: the ticket rests
            # in the Review state marked fleet.review_pending, the Fleet
            # Manager routes the review to the peer, and the peer's grant
            # lands back as done. It is not the human gate, so it must not
            # hold the pass or run the then-steps yet.
            _review_req = outcome.get("review") if isinstance(outcome.get("review"), dict) else None
            if _review_req is None and isinstance(final.get("review"), dict):
                _review_req = final["review"]
            _trail_rows = final.get("trail") or []
            _last_exit = str(_trail_rows[-1].get("exit") or "") if _trail_rows and isinstance(_trail_rows[-1], dict) else ""
            if outcome["status"] in ("complete", "review") and (_review_req is not None or _last_exit == "review"):
                peer = str((_review_req or {}).get("peer") or "")
                lane = str((_review_req or {}).get("lane") or "")
                fleet_meta = dict(ticket.get("fleet")) if isinstance(ticket.get("fleet"), dict) else {}
                fleet_meta.update({"review_pending": peer, "review_lane": lane})
                board.update(ticket["id"], state="review", fleet=fleet_meta,
                             trail={"event": "review-requested", "peer": peer, "lane": lane,
                                    "pass_id": pass_id, "at": time.time()})
                return {"status": "review_pending", "envelope": final, "reason": "",
                        "peer": peer, "lane": lane}
            if outcome["status"] == "routed":
                # Route-to-lane parked the pass: the ticket rests in the named
                # lane (its next home until a human or a lane-watcher moves
                # it), the worktree is KEPT — the work may still be mid-flight
                # — and the audit trail carries the hop row.
                lane = str(outcome.get("lane") or "")
                board.update(ticket["id"], list=lane,
                             trail={"event": "routed", "lane": lane,
                                    "pass_id": pass_id, "at": time.time()})
                return {"status": "routed", "envelope": final, "reason": "", "lane": lane}
            if outcome["status"] == "complete" and self.gate == "human":
                board.update(ticket["id"], state="review",
                             trail={"event": "gate-park", "pass_id": pass_id, "at": time.time()})
                return {"status": "gate", "envelope": final, "reason": ""}
            if outcome["status"] == "complete":
                board.update(ticket["id"], state="done",
                             trail={"event": "finished", "pass_id": pass_id, "at": time.time()})
                if worktree is not None and not shared_tree:
                    self._release_worktree(worktree)
                return {"status": "done", "envelope": final, "reason": ""}
            # THE LINE MANAGER: classify before the user ever sees this.
            # Scope: give_up surrenders + loopback-exhausted send_backs —
            # an `error` exit keeps its older contract (files to Triage
            # with the message verbatim; provider outages ride the
            # connection cycle separately).
            _trail = final.get("trail") or []
            _last_exit = str(_trail[-1].get("exit") or "") if _trail and isinstance(_trail[-1], dict) else ""
            if _last_exit not in ("give_up", "send_back"):
                board.update(ticket["id"], state="triage",
                             trail={"event": "triage", "reason": outcome.get("reason", ""), "pass_id": pass_id, "at": time.time()})
                self._triage_dependents(ticket["id"])
                if worktree is not None and not shared_tree:
                    self._release_worktree(worktree)
                return {"status": "triage", "envelope": final, "reason": outcome.get("reason", "")}
            reason_text = str(outcome.get("reason", ""))
            # LLM classifier over the deterministic floor (bench-gated;
            # any failure leaves the floor standing).
            verdict = self._classify_roadblock_model(ticket, reason_text) or _classify_roadblock(reason_text)
            retries = int(ticket.get("roadblock_retries") or 0)
            if verdict["action"] != "triage" and retries >= 2:
                verdict = {**verdict, "action": "triage",
                           "note": verdict["note"] + " (manager retry budget exhausted after %d internal retries)" % retries,
                           "question": verdict.get("question") or "This ticket has already been re-allocated %d times without success. Should its scope, workspace or acceptance change?" % retries}
            manager_note = "[from manager] Roadblock classified as %s — %s" % (verdict["class"], verdict["note"])
            if verdict["action"] == "triage":
                if verdict.get("question"):
                    manager_note += "\nManager question: %s" % verdict["question"]
                board.update(ticket["id"], state="triage",
                             trail={"event": "triage", "station": "manager", "text": manager_note,
                                    "reason": reason_text, "pass_id": pass_id, "at": time.time()})
                self._triage_dependents(ticket["id"])
                if worktree is not None and not shared_tree:
                    self._release_worktree(worktree)
                return {"status": "triage", "envelope": final, "reason": reason_text}
            requeue: Dict[str, Any] = {"state": "queued", "list": "queued", "roadblock_retries": retries + 1}
            if verdict["class"] == "allocation":
                requeue["worktree"] = None
                requeue["worktree_decision"] = None
                if worktree is not None and not shared_tree:
                    self._release_worktree(worktree)
            board.update(ticket["id"], trail={"event": "manager", "station": "manager", "text": manager_note,
                                              "reason": reason_text, "pass_id": pass_id, "at": time.time()}, **requeue)
            return {"status": "requeued", "envelope": final, "reason": reason_text}
        except _PlantStopped:
            # Stop released a held connection cycle: the ticket stays in its
            # lane (in flight), unfiled — never triaged for an outage.
            try:
                board.update(ticket["id"], trail={"event": "released", "at": time.time()})
            except Exception:
                pass
            return {"status": "held", "envelope": dict(ticket), "reason": "plant stopped"}
        except Exception as exc:  # a lane failure is a triage outcome, never a lost ticket
            try:
                board.update(ticket["id"], state="triage",
                             trail={"event": "error", "reason": "%s: %s" % (type(exc).__name__, exc)})
                self._triage_dependents(ticket["id"])
            except Exception:
                pass
            if worktree is not None and self._worktree_scope() == "ticket":
                self._release_worktree(worktree)
            return {"status": "triage", "envelope": dict(ticket), "reason": "%s: %s" % (type(exc).__name__, exc)}
        finally:
            with self._lock:
                self._active -= 1

    # -- a pass: one claimed batch, gate hold, then steps, report ----------------

    def _run_pass(self, batch: List[Dict[str, Any]], pass_id: str) -> Dict[str, Any]:
        board = self._board
        _log.debug("pass %s claimed %s", pass_id, [t["id"] for t in batch])
        outcomes: Dict[str, Dict[str, Any]] = {}
        futures = {self._executor.submit(self._run_ticket, ticket, pass_id): ticket for ticket in batch}
        for future, ticket in futures.items():
            outcomes[ticket["id"]] = future.result()
        _log.info("pass %s outcomes: %s", pass_id,
                  {tid: o.get("status") for tid, o in outcomes.items()})

        parked = [tid for tid, o in outcomes.items() if o["status"] == "gate"]
        held = False
        if parked:
            _log.debug("pass %s parked at gate: %s", pass_id, parked)
        if parked and self.gate == "human":
            if self.gate_handler is not None:
                dispositions = self.gate_handler([board.get(tid) for tid in parked]) or {}
                for tid, state in dispositions.items():
                    if state in ("done", "triage"):
                        board.update(tid, state=state,
                                     trail={"event": "gate-dispose", "disposition": state})
            # The hold: this pass does not walk past the gate while the
            # review lane has anything in it (the Circuitry rule). Stop
            # releases the pass without a drain; parked tickets stay parked.
            # Tickets parked for EXTERNAL approval (fleet.review_pending)
            # are not this gate's to drain — they wait on their peer.
            def _gate_waiting() -> List[Dict[str, Any]]:
                return [t for t in board.list("review")
                        if not ((t.get("fleet") or {}).get("review_pending"))]
            while _gate_waiting() and not self._stop.is_set():
                self._stop.wait(0.05)
            held = bool(_gate_waiting())
            for tid in parked:
                current = board.get(tid)
                if current and current["state"] == "done":
                    outcomes[tid] = {**outcomes[tid], "status": "done"}

        if self.worktrees and self._worktree_scope() != "ticket":
            for tid in outcomes:
                record = board.get(tid)
                if record and record.get("worktree") and record.get("state") != "review" \
                        and outcomes[tid].get("status") != "routed":
                    self._release_worktree(Path(record["worktree"]))

        # An approved spec draft is pinned and split: its jobs file to Backlog.
        if not held:
            for tid, outcome in outcomes.items():
                if outcome["status"] != "done":
                    continue
                record = board.get(tid)
                if record and record.get("kind") == "spec":
                    self._split_spec(record)

        then_results: List[Dict[str, Any]] = []
        approved = [tid for tid, o in outcomes.items() if o["status"] == "done"]
        if not held and self.then_items and approved:
            batch_work: Dict[str, Any] = {
                "tickets": [board.get(tid) for tid in approved],
                "results": {tid: outcomes[tid]["envelope"] for tid in approved},
                "pass_id": pass_id,
            }
            for item in self.then_items:
                key = station_key(item, resolve_station(item))
                role = item.role if isinstance(item, Station) else item if isinstance(item, str) else key
                if role == "integrate":
                    # EXPERIMENTAL never auto-merges: its tree lands only
                    # when the user promotes the spec (Lands-as → branch or
                    # shared). Held here, named, until then.
                    experimental = sorted({
                        _parent_of(board.get(tid) or {}) or tid
                        for tid in approved
                        if _lands_as_of(board.get(tid) or {}, board) == "experimental"})
                    if experimental:
                        then_results.append({"station": key, "exit": "held",
                                             "summary": "integrate-held: experimental feature(s) %s "
                                                        "are not promoted — set Lands as to Branch or "
                                                        "Shared on the spec to land them"
                                                        % ", ".join(experimental)})
                        continue
                    # THE LAST-MEMBER RULE: a feature's tree merges only when
                    # its last member is Done — a sibling still walking (or
                    # live elsewhere) holds the merge, never partial.
                    held_features = []
                    for tid in approved:
                        record = board.get(tid) or {}
                        parent = _parent_of(record)
                        if not parent:
                            continue
                        siblings = [t for t in board.list()
                                    if _parent_of(t) == parent and t["id"] != tid
                                    and t.get("state") not in ("done", "triage")]
                        if siblings:
                            held_features.append(parent)
                    if held_features:
                        then_results.append({"station": key, "exit": "held",
                                             "summary": "integrate-held: feature(s) %s still have members walking"
                                                        % ", ".join(sorted(set(held_features)))})
                        continue
                result = self._call_station_item(item, dict(batch_work), self._root)
                then_results.append({"station": key, "exit": str(result.get("exit", "complete")),
                                     "summary": result.get("summary", "")})
                if str(result.get("exit", "complete")) not in ("complete", "notify", "attach", "file_ticket"):
                    break

        report = {
            "pass_id": pass_id,
            "tickets": {tid: o["status"] for tid, o in sorted(outcomes.items())},
            "reasons": {tid: o.get("reason", "") for tid, o in outcomes.items() if o.get("reason")},
            "then": then_results,
            "held_at_gate": held,
            "at": time.time(),
        }
        for tid, outcome in outcomes.items():
            status = str(outcome.get("status") or "")
            if status == "review_pending":
                self._fleet_emit("review.requested", tid, pass_id=pass_id,
                                 peer=outcome.get("peer", ""), lane=outcome.get("lane", ""))
                continue
            kind = {"done": "ticket.done", "gate": "ticket.review",
                    "triage": "ticket.triage", "requeued": "ticket.requeued"}.get(status)
            if kind:
                self._fleet_emit(kind, tid, pass_id=pass_id, reason=outcome.get("reason", ""))
        self._fleet_emit("pass.completed", None, pass_id=pass_id,
                         tickets=report["tickets"], held_at_gate=held)
        board.report(report)
        return report

    def _claim_batch(self, free_lanes: int, pass_id: str) -> List[Dict[str, Any]]:
        self._refresh_loopbacks()
        board = self._board
        if free_lanes < 1:
            return []
        if self.budget_tokens is not None and self._budget_exceeded():
            # The budget is a spend ceiling, not a queue rule: stop claiming
            # and say so in the status payload; raising the cap resumes.
            return []
        done_ids = frozenset(t["id"] for t in board.list("done"))
        # Specs first (the conceptual claim order): a draft spec is claimed
        # ahead of tickets, walks the pipeline, and is split on approval.
        specs = [t for t in board.list("queued")
                 if t.get("kind") == "spec" and str(t.get("list") or "").lower() == "specs"]
        plan: List[Dict[str, Any]] = []
        for spec in specs[:free_lanes]:
            plan.append({"ticket_id": spec["id"], "lane": len(plan),
                         "feature": {"id": spec["id"], "members": [spec["id"]],
                                     "order": len(plan), "reason": "spec draft"},
                         "worktree": False})  # drafting a spec needs no tree
        ready = [t for t in board.ready(self.queue) if self._cross_deps_met(t)]
        overlay_comments: List[Dict[str, Any]] = []
        if ready and len(plan) < free_lanes:
            if isinstance(self.manager, DefaultManager):
                self.manager.worktree_scope = self._worktree_scope()
                self.manager.worktrees = self.worktrees
            ticket_plan = self.manager.plan(ready, free_lanes - len(plan), done_ids)
            if isinstance(self.manager, DefaultManager):
                # The manager session overlays the deterministic floor when
                # there is something to judge; a failed/absent session
                # leaves the floor standing (advisory contract).
                eligible = [t for t in ready if set(_deps_of(t)).issubset(set(done_ids))]
                overlay = _ManagerSession(self).plan(eligible, done_ids, ticket_plan)
                if overlay and overlay.get("groups"):
                    ticket_plan = self._merge_manager_overlay(ticket_plan, overlay, eligible)
                    overlay_comments = overlay.get("comments") or []
            plan += _validate_plan(ticket_plan, ready, free_lanes - len(plan))
            # THE SELECTOR OVERRIDES (lands-as is user data on the spec):
            # whatever the manager/floor decided, the spec's Lands-as wins —
            # shared builds in the main checkout, branch/experimental get
            # their feature tree. Spec drafts keep their no-tree claim.
            ready_by_id = {t["id"]: t for t in ready}
            for assignment in plan:
                record = ready_by_id.get(assignment["ticket_id"])
                if not record or record.get("kind") == "spec":
                    continue
                lands = _lands_as_of(record, board)
                if not lands:
                    continue
                feature = assignment.get("feature") or {}
                key = feature.get("id") or _parent_of(record) or record["id"]
                assignment["worktree"] = _worktree_decision_for_lands(lands, key)
                if isinstance(feature, dict):
                    feature["lands_as"] = lands
        elif not plan:
            pass  # an empty ready set still leaves the triggers a chance
        # LANE-TRANSITION TRIGGERS (the RECEIVE half of the node vocabulary):
        # a ticket arriving in / moving into a trigger lane is work for this
        # factory — the arrival IS the trigger, so it claims directly (no
        # queue status, no manager grouping). A ticket that leaves the lane
        # clears its stamp, so moving back in fires again: arrival and
        # move-into are one mechanism (owner, 2026-12-16).
        if self._triggers and len(plan) < free_lanes:
            taken = {str(p["ticket_id"]) for p in plan}
            for trig in self._triggers:
                lane = str(trig.get("lane") or "")
                if not lane:
                    continue
                for t in board.list():
                    if len(plan) >= free_lanes:
                        break
                    tid = str(t.get("id") or "")
                    if t.get("list") != lane:
                        if t.get("triggered") == lane:
                            try:
                                board.update(tid, triggered=None)
                            except Exception:
                                pass
                        continue
                    if tid in taken or t.get("triggered") == lane or t.get("state") == "done":
                        continue
                    if not self._cross_deps_met(t):
                        continue
                    taken.add(tid)
                    try:
                        board.update(tid, triggered=lane)
                    except Exception:
                        pass
                    plan.append({"ticket_id": tid, "lane": len(plan),
                                 "feature": {"id": tid, "members": [tid], "order": len(plan),
                                             "reason": "lane trigger %s" % lane}})
        if not plan:
            return []
        batch: List[Dict[str, Any]] = []
        for assignment in plan:
            fields: Dict[str, Any] = {}
            if assignment.get("feature"):
                fields["thread_group"] = assignment["feature"]
            if "worktree" in assignment:
                fields["worktree_decision"] = assignment["worktree"]
            ticket = board.claim(assignment["ticket_id"], lane=assignment.get("lane"))
            board.update(ticket["id"], trail={"event": "claimed", "pass_id": pass_id, "at": time.time(),
                                              "lane": assignment.get("lane")}, **fields)
            batch.append(board.get(ticket["id"]) or ticket)
            self._fleet_emit("ticket.claimed", ticket["id"], pass_id=pass_id)
        for comment in overlay_comments:
            target_id = str(comment.get("itemId"))
            if any(t["id"] == target_id for t in batch):
                board.update(target_id, trail={"event": "note", "station": "manager",
                                                "text": str(comment.get("text") or "")[:500],
                                                "at": time.time()})
        return batch

    def _merge_manager_overlay(self, floor: List[Dict[str, Any]], overlay: Dict[str, Any],
                               eligible: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Bench-hardened merge (parity with Circuitry's mergeWithDeterministic):
        the deterministic floor is LAW — groups formed from user rows and
        spec parenting are never broken or replaced (a rushed live session
        regrouped them by title topic: 46% false links on the big-mixed
        bench, 2026-12-15). The overlay judges only tickets the floor left
        ungrouped (standalone floor assignments are not settled groups)."""
        eligible_ids = {t["id"] for t in eligible}
        settled: set = set()
        for assignment in floor:
            members = (assignment.get("feature") or {}).get("members") or []
            if len(members) >= 2:
                settled.update(members)
        merged: List[Dict[str, Any]] = []
        covered: set = set()
        lane = 0
        for group in overlay.get("groups") or []:
            members = [m for m in group["members"] if m in eligible_ids and m not in settled]
            if len(members) < 2:
                continue
            scope = self._worktree_scope()
            if not self.worktrees:
                decision: Any = False
            elif scope == "release":
                decision = {"scope": "release"}
            elif scope == "spec":
                decision = {"key": group["slug"], "scope": "spec"}
            else:
                decision = {"key": members[0], "scope": "ticket"}
            merged.append({
                "ticket_id": members[0], "lane": lane,
                "feature": {"id": group["id"], "members": members, "order": lane, "reason": group["reason"]},
                "worktree": decision,
            })
            covered.update(members)
            lane += 1
        for assignment in floor:
            if assignment["ticket_id"] in covered:
                continue
            if assignment["ticket_id"] not in eligible_ids:
                continue
            merged.append({**assignment, "lane": lane})
            lane += 1
        return merged

    # -- entry points -------------------------------------------------------------

    def _begin(self) -> None:
        if self._running:
            raise CircuitFlowError("factory %r is already running" % self.name)
        self._start()
        self._stop.clear()
        self._executor = ThreadPoolExecutor(max_workers=self.lanes, thread_name_prefix="circuitflow-%s" % self.name)
        self._running = True
        _log.info("factory %s capabilities: %s", self.name, self.capabilities())

    def _serving(self, board_ui: Optional[bool], host: str, password: Optional[str],
                 has_users: bool = False) -> Optional[str]:
        """Resolve the served-board options; returns the password to use.

        Serving follows ownership: a lib-owned board ("local") is served by
        default; an external/custom board is not, unless board_ui=True.
        A non-loopback bind without a password refuses to start.
        """
        enabled = (self.board_spec == "local") if board_ui is None else bool(board_ui)
        if not enabled:
            return None
        resolved = password if password is not None else os.environ.get("CIRCUITFLOW_BOARD_PASSWORD")
        if has_users:
            resolved = resolved or "users"  # per-user passwords satisfy the rule
        if host not in ("127.0.0.1", "localhost", "::1") and not resolved:
            raise CircuitFlowError(
                "serve(host=%r) without a password would expose the board "
                "(gate dispositions included) unauthenticated — pass "
                "serve(password=...) or set CIRCUITFLOW_BOARD_PASSWORD" % host
            )
        return resolved or ""

    def _finish(self) -> None:
        if self._board_server is not None:
            self._board_server.stop()
            self._board_server = None
            self.board_url = None
        self._stop.set()
        for thread in self._pass_threads:
            thread.join()
        self._pass_threads = []
        if self._executor is not None:
            self._executor.shutdown(wait=True)
            self._executor = None
        self._watcher_stop = None
        self._running = False

    # -- fleet reporting ---------------------------------------------------------

    def _fleet_emit(self, kind: str, ticket_id: Optional[str] = None, **payload: Any) -> Dict[str, Any]:
        return self._fleet_events.append(kind, ticket_id, **payload)

    def fleet_event(self, kind: str, ticket_id: Optional[str] = None, **payload: Any) -> Dict[str, Any]:
        """Record a lifecycle event for the Fleet Manager (then-steps and
        hooks call this; the plant's own seams emit claimed/done/review/
        triage/pass events automatically)."""
        return self._fleet_emit(kind, ticket_id, **payload)

    def report_release(self, kind: str = "pr_opened", *, release_train: str = "",
                       branch: str = "", pr_url: str = "", commit: str = "",
                       ticket_id: Optional[str] = None, **extra: Any) -> Dict[str, Any]:
        """The post-gate release signal a Notify Fleet step sends: the
        branch pushed and/or the PR opened, for a named release train."""
        short = str(kind).lower().replace("release.", "")
        event_kind = {"branch_pushed": "release.branch_pushed", "branch": "release.branch_pushed",
                      "pr_opened": "release.pr_opened", "pr": "release.pr_opened",
                      "opened": "release.pr_opened", "pushed": "release.pushed"}.get(short,
                                                                                      "release.%s" % short)
        artifacts = {"branch": branch, "pr_url": pr_url, "commit": commit, **extra}
        return self._fleet_emit(event_kind, ticket_id, release_train=release_train,
                                artifacts={k: v for k, v in artifacts.items() if v != ""})

    def _fleet_descriptor(self, url: Optional[str] = None) -> Dict[str, Any]:
        from . import __version__ as _version
        board = self._board if self._board is not None else MemoryBoard()
        paused = False
        if self._fleet_paused_cb is not None:
            try:
                paused = bool(self._fleet_paused_cb())
            except Exception:
                paused = False
        return fleet_info(board, self.fleet, running=self._running, paused=paused,
                          url=url, version=_version)

    def _fleet_sync_once(self) -> bool:
        """One push/pull round with the Fleet Manager, when connected.
        Queued events wait in the log; pending actions are applied and
        acked. Never raises: the plant keeps working locally."""
        if self._board is None:
            return False
        try:
            cfg = self._load_config()
            manager_url = str(cfg.get("fleetManagerUrl") or "").rstrip("/")
            token = load_fleet_credential(self._config_path()).get("token")
            if not manager_url or not token:
                return False
            remote = RemoteFactory(manager_url, str(token), timeout=5.0)
            try:
                remote.heartbeat()
                if time.time() - getattr(self, "_fleet_last_saved", 0.0) > 30:
                    self._fleet_last_saved = time.time()
                    BoardConfig(self._config_path()).save({"fleetLastSyncAt": time.time()})
            except Exception:
                pass
            pending = self._fleet_events.since(self._fleet_reported_seq)
            if pending.get("events"):
                remote.report_events(pending["events"])
                self._fleet_reported_seq = int(pending.get("seq") or self._fleet_reported_seq)
            scopes = [str(s) for s in (cfg.get("fleetScopes") or [])]
            allow_queue = bool(self.fleet.get("allow_fleet_queue")) or "ticket.queue" in scopes
            for action in remote.pending_actions():
                action_id = str(action.get("action_id") or "")
                if action_id and action_id in self._fleet_actions_seen:
                    result = {"status": "applied", "deduped": True}
                else:
                    if action_id:
                        self._fleet_actions_seen.add(action_id)
                    if str(action.get("kind") or "") == "release.trigger":
                        result = self._release_trigger(str((action.get("payload") or {}).get("ticket_id")
                                                           or action.get("ticket_id") or ""))
                    else:
                        result = apply_fleet_action(self._board, action, allow_queue=allow_queue)
                try:
                    remote.ack_action(action_id, result)
                except Exception:
                    pass
            return True
        except Exception as exc:
            _log.debug("fleet sync deferred: %s", exc)
            return False

    def _fleet_sync_loop(self, stop: threading.Event) -> None:
        while not stop.wait(1.0):
            self._fleet_sync_once()

    def _release_trigger(self, ticket_id: str) -> Dict[str, Any]:
        """A review grant landed: run this factory's then-steps (integrate,
        deploy, release-pr) for the single approved ticket, so the release
        pipeline deploys where the designed flow sends it. Deploy targets
        resolve per ticket — an edge-level override carried on the filed
        ticket's fleet metadata wins over the factory's own deploy default
        (see fleet.resolve_deploy_targets) — and ride in the batch as
        ``deploy_targets`` for generated deploy stations."""
        board = self._board
        record = board.get(ticket_id)
        if record is None:
            return {"status": "rejected", "reason": "ticket not found: %s" % ticket_id}
        if str(record.get("state") or "").lower() != "done":
            return {"status": "rejected", "reason": "ticket %s is not done yet" % ticket_id}
        if not self.then_items:
            return {"status": "applied", "summary": "no then-steps configured"}
        batch_work: Dict[str, Any] = {
            "tickets": [record],
            "results": {},
            "pass_id": "release-%s" % ticket_id,
            "deploy_targets": resolve_deploy_targets(self.fleet, record),
        }
        results: List[Dict[str, Any]] = []
        for item in self.then_items:
            key = station_key(item, resolve_station(item))
            result = self._call_station_item(item, dict(batch_work), self._root)
            results.append({"station": key, "exit": str(result.get("exit", "complete")),
                            "summary": result.get("summary", "")})
            if str(result.get("exit", "complete")) not in ("complete", "notify", "attach", "file_ticket"):
                break
        self._fleet_emit("release.triggered", ticket_id,
                         results=[{r["station"]: r["exit"]} for r in results])
        return {"status": "applied", "results": results}

    def _cross_deps_met(self, ticket: Dict[str, Any]) -> bool:
        """Cross-factory depends_on gate: dict entries
        {factory_ref|factory, ticket_id} must read done (or parked at
        review, which counts as finished for claiming) on their peer.
        Unreachable peers mean 'wait', never 'crash the claim'."""
        deps = [d for d in (ticket.get("depends_on") or ticket.get("dependsOn") or [])
                if isinstance(d, dict)]
        if not deps:
            return True
        peers = {}
        for peer in self.fleet.get("peers") or []:
            if isinstance(peer, dict):
                peers[str(peer.get("ref") or "")] = peer
                peers[str(peer.get("id") or "")] = peer
        for dep in deps:
            ref = str(dep.get("factory_ref") or dep.get("factory") or "")
            tid = str(dep.get("ticket_id") or dep.get("ticket") or "")
            peer = peers.get(ref) or peers.get(ref.split(":")[-1])
            if peer is None or not peer.get("url") or not tid:
                return False
            cache_key = "%s:%s" % (ref, tid)
            cached = self._cross_dep_cache.get(cache_key)
            if cached and time.time() - cached[0] < 5.0:
                if not cached[1]:
                    return False
                continue
            token = os.environ.get(str(peer.get("token_env") or "")) or None
            try:
                remote_ticket = RemoteFactory(str(peer["url"]), token, timeout=3.0).ticket(tid)
                met = str(remote_ticket.get("state") or "").lower() in ("done", "review")
                # A review lane holding this factory's OWN gate counts as
                # finished; a ticket parked awaiting an EXTERNAL approval
                # grant does not — downstream waits for the grant as done.
                if met and str(remote_ticket.get("state") or "").lower() == "review":
                    _prov = remote_ticket.get("fleet") if isinstance(remote_ticket.get("fleet"), dict) else {}
                    if _prov.get("review_pending"):
                        met = False
            except Exception:
                met = False
            self._cross_dep_cache[cache_key] = (time.time(), met)
            if not met:
                return False
        return True

    def once(self) -> Dict[str, Any]:
        """One batch, end to end, then return its report (the CI mode)."""
        self._begin()
        try:
            pass_id = "pass-%d" % int(time.time() * 1000)
            batch = self._claim_batch(self._free_lanes(), pass_id)
            if not batch:
                return {"pass_id": pass_id, "tickets": {}, "then": [], "idle": True}
            return self._run_pass(batch, pass_id)
        finally:
            self._finish()

    def serve(self, *, poll_interval: float = 0.5,
              stop_event: Optional[threading.Event] = None,
              host: str = "127.0.0.1", port: Optional[int] = None,
              password: Optional[str] = None,
              users: Optional[Dict[str, Any]] = None,
              oidc: Optional[Dict[str, Any]] = None,
              board_ui: Optional[bool] = None,
              start_paused: bool = False,
              fleet_token: Optional[str] = None) -> Dict[str, Any]:
        """Run the plant until stopped: watch, claim, allocate, walk, gate.

        Keeps claiming while passes wait at the gate. Stops on Ctrl-C or
        when `stop_event` is set; a stop releases held passes without a
        drain (parked tickets stay parked, restartable from the board).
        The served board's Stop button stops claiming only (running
        walks finish to the gate) and Run resumes — the board stays up.
        `start_paused=True` comes up paused the same way.

        With a lib-owned board this also serves the board in the browser
        (the plant's own board, §26.12) at `http://host:port` — see
        `self.board_url` while running. `board_ui` overrides the derived
        default; `password` (or CIRCUITFLOW_BOARD_PASSWORD) puts the
        served board behind a login.
        """
        serving_password = self._serving(board_ui, host, password,
                                         has_users=bool(users) or bool(oidc))
        watcher_stop = stop_event or threading.Event()
        self._watcher_stop = watcher_stop
        # SIGTERM is the platform's stop signal (systemd/K8s/managed
        # containers): turn it into the same graceful stop as Ctrl-C.
        _old_sigterm = None
        try:
            if threading.current_thread() is threading.main_thread():
                _old_sigterm = signal.getsignal(signal.SIGTERM)
                signal.signal(signal.SIGTERM, lambda *_a: watcher_stop.set())
        except (ValueError, OSError, RuntimeError):
            _old_sigterm = None
        paused = threading.Event()
        self._fleet_paused_cb = paused.is_set
        threading.Thread(target=self._fleet_sync_loop, args=(watcher_stop,),
                         name="circuitflow-fleet-sync", daemon=True).start()
        if start_paused:
            paused.set()
        self._begin()
        passes = 0
        served_url: Optional[str] = None
        try:
            if serving_password is not None:
                if self.lane_names:
                    seeded = BoardConfig(self._config_path())
                    merged = {**self.lane_names, **seeded.lane_names()}
                    if merged != seeded.lane_names():
                        seeded.save({"laneNames": merged})
                if self.show_token_usage is not None:
                    # The code declaration seeds the footer switch once;
                    # the board panel's value wins from then on.
                    seeded = BoardConfig(self._config_path())
                    if seeded.get("showTokenUsage") is None:
                        seeded.save({"showTokenUsage": self.show_token_usage})
                server = BoardServer(self._board,
                                     password=(serving_password or None) if serving_password != "users" else None,
                                     users=users, oidc=oidc,
                                     config=BoardConfig(self._config_path()),
                                     project_label=str(self._root), queue=self.queue,
                                     on_pause=paused.set, on_resume=paused.clear,
                                     is_paused=paused.is_set, board_name=self.board_name,
                                     username=self.board_username,
                                     station_names=[key for key, _ in self._pipeline],
                                     on_spec_split=self.run_spec_split,
                                     fleet_config=self.fleet,
                                     fleet_action_hook=self._release_trigger,
                                     fleet_descriptor=self._fleet_descriptor,
                                     fleet_events=self._fleet_events,
                                     fleet_token=fleet_token)
                try:
                    served_url = server.start(host, 8000 if port is None else port)
                except OSError as exc:
                    raise CircuitFlowError(
                        "could not serve the board on %s:%s: %s" % (host, 8000 if port is None else port, exc)
                    ) from exc
                self._board_server = server
                self.board_url = served_url
                _log.info("factory %s serving board at %s paused=%s", self.name, served_url, paused.is_set())
            while not watcher_stop.is_set():
                if paused.is_set():
                    watcher_stop.wait(poll_interval)
                    continue
                with self._lock:
                    self._pass_threads = [t for t in self._pass_threads if t.is_alive()]
                free = self._free_lanes()
                if free > 0:
                    pass_id = "pass-%d-%d" % (int(time.time() * 1000), passes)
                    batch = self._claim_batch(free, pass_id)
                    if batch:
                        passes += 1
                        thread = threading.Thread(
                            target=self._run_pass, args=(batch, pass_id),
                            name="circuitflow-pass", daemon=True,
                        )
                        self._pass_threads.append(thread)
                        thread.start()
                        continue
                watcher_stop.wait(poll_interval)
        except KeyboardInterrupt:
            pass
        finally:
            served_url = served_url or self.board_url
            watcher_stop.set()
            if _old_sigterm is not None:
                try:
                    signal.signal(signal.SIGTERM, _old_sigterm)
                except (ValueError, OSError, RuntimeError):
                    pass
            self._finish()
        reports = self._board.reports() if self._board else []
        return {"passes": passes, "reports": reports, "board_url": served_url}


def factory(
    _fn: Optional[Callable[..., Any]] = None,
    *,
    board: Any = "local",
    project: str = ".",
    queue: Optional[Dict[str, Any]] = None,
    manager: Any = None,
    lanes: int = 3,
    worktrees: bool = False,
    pipeline: Optional[Iterable[Any]] = None,
    lane: Optional[Callable[..., Any]] = None,
    loopbacks: Optional[Dict[Any, Any]] = None,
    loopback_retries: Optional[int] = None,
    gate: Optional[str] = None,
    then: Optional[Iterable[Any]] = None,
    stations: Optional[Iterable[Any]] = None,
    gate_handler: Optional[Callable[[List[Dict[str, Any]]], Dict[str, str]]] = None,
    name: Optional[str] = None,
    board_name: Optional[str] = None,
    board_username: Optional[str] = None,
    board_project: Optional[str] = None,
    model: Any = None,
    utility_model: Any = None,
    fallback_model: Any = None,
    max_steps: Optional[int] = None,
    max_duration: Optional[float] = None,
    maximize_throughput: Optional[bool] = None,
    house_rules: Optional[str] = None,
    local_test_strategy: Optional[str] = None,
    cloud_test_strategy: Optional[str] = None,
    environment: Optional[str] = None,
    worktree_scope: str = "ticket",
    max_worktrees: Optional[int] = None,
    max_threads: Optional[int] = None,
    station_trace: Optional[bool] = None,
    show_token_usage: Optional[bool] = None,
    lane_names: Optional[Dict[str, str]] = None,
    github: Optional[Dict[str, Any]] = None,
    jira: Optional[Dict[str, Any]] = None,
    splitter: Optional[Callable[[Dict[str, Any]], List[Dict[str, Any]]]] = None,
    spec_split_brief_file: Optional[str] = None,
    config: Optional[Dict[str, Any]] = None,
    fleet: Optional[Dict[str, Any]] = None,
    triggers: Optional[List[Dict[str, Any]]] = None,
) -> Any:
    """Declare a plant (shortform), or decorate a lane subflow (longform).

    Shortform: `release_factory = factory(board="local", pipeline=[...])`.
    Longform:  `@factory(board="local", gate="human")` over a function whose
    body is the per-ticket lane the manager's streams run.

    Model names (`model=`, `utility_model=`, `fallback_model=`) resolve
    against CONFIG — this file's CONFIG by default, or `config=` given."""
    if config is None:
        config = sys._getframe(1).f_globals.get("CONFIG")
        if not isinstance(config, dict):
            config = None

    def build(lane_fn: Optional[Callable[..., Any]] = None) -> Factory:
        return Factory(
            board=board, project=project, queue=queue, manager=manager, lanes=lanes,
            worktrees=worktrees, pipeline=pipeline, lane=lane_fn or lane,
            loopbacks=loopbacks, loopback_retries=loopback_retries, gate=gate,
            then=then, stations=stations, gate_handler=gate_handler,
            name=name or (getattr(lane_fn, "__name__", None) if lane_fn else None),
            board_name=board_name, board_username=board_username, board_project=board_project,
            model=model, utility_model=utility_model, fallback_model=fallback_model,
            max_steps=max_steps, max_duration=max_duration,
            maximize_throughput=maximize_throughput, house_rules=house_rules,
            local_test_strategy=local_test_strategy, cloud_test_strategy=cloud_test_strategy,
            environment=environment, worktree_scope=worktree_scope,
            max_worktrees=max_worktrees, max_threads=max_threads,
            station_trace=station_trace, show_token_usage=show_token_usage, lane_names=lane_names,
            github=github, jira=jira, splitter=splitter,
            spec_split_brief_file=spec_split_brief_file, config=config, fleet=fleet,
            triggers=triggers,
        )

    # Decorator use (`@factory(board=...)` over a lane body) has neither a
    # pipeline nor a lane yet — it returns the builder. A call that names a
    # pipeline/lane is the plant itself. A bare `@factory` passes the fn.
    if callable(_fn):
        return build(_fn)  # type: ignore[return-value]
    if pipeline or lane:
        return build()
    return build
