"""Stations: a harness session with a role.

A station is one step of a factory lane — research, build, validate, review.
The ROLE is the preset: it supplies the exit operations (how the station may
finish), the tool grants (what it may touch) and the standing brief. A brief
or docstring can add instructions; it can never remove the role's powers.

    # Extra instructions to the review station
    @station(role="review")
    def review(work: dict) -> dict:
        'Use headless Playwright for visual review.'

is a review station tuned with one extra instruction. A station with nothing
extra needs no function at all — name the role in the pipeline and its
default station runs. The function body is the docstring, never code: code
around a session goes in the optional `before=`/`after=` hooks.
"""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from .debuglog import get_logger
from .harness.api import harness as _harness
from .harness.exit import resolve_definitions

_log = get_logger("station")


#: The role palette and what each role brings. Exits are the powers a brief
#: cannot remove; tools are harness grants (browser/git extras ride `tools=`).
ROLES: Dict[str, Dict[str, Any]] = {
    "plan": {
        "title": "Plan",
        "exits": ("complete", "give_up", "file_ticket", "notify", "error"),
        "tools": ("read", "list", "search", "web"),
        "brief": "You research the work and write the plan: what to change, "
                 "in what order, and how each part will be checked. You do not "
                 "make the change yourself. Pull checklist(domain) for the target "
                 "kind (web, mobile-app, app, game-2d, game-3d, 3d, api, cli, "
                 "media) when writing the checks — add its applicable failure "
                 "modes as checks.",
    },
    "build": {
        "title": "Build",
        "exits": ("complete", "give_up", "error"),
        "tools": ("read", "write", "list", "search", "shell", "web"),
        "brief": "You make the change the ticket asks for, in this project. "
                 "Keep it the smallest change that satisfies the ticket. Pull "
                 "checklist(domain) for the target kind when the ticket names one "
                 "and avoid its named pitfalls (e.g. z-fighting in 3D).",
    },
    "validate": {
        "title": "Validate",
        "exits": ("complete", "send_back", "error"),
        "tools": ("read", "list", "search", "shell", "web"),
        "brief": "You check the work for correctness: run the project's checks "
                 "and gather evidence. If it is wrong, send it back naming "
                 "exactly what is wrong and what would satisfy it. Pull "
                 "checklist(domain) for the kind of surface this ticket changes "
                 "and turn applicable items into checks with their own evidence.",
    },
    "review": {
        "title": "Review",
        "exits": ("complete", "send_back", "file_ticket", "attach", "error"),
        "tools": ("read", "list", "search", "shell", "web"),
        "brief": "You judge fitness: drive or render what was built and say "
                 "whether it is fit to ship. FAST PATH — NO VISUAL SURFACE: when "
                 "the ticket has no human-visible surface (API, library, data/schema, "
                 "config, pure refactor), or the plan marks skip-visual / skip_visual, "
                 "complete immediately with summary \"no visual surface — nothing to "
                 "review\" — do NOT open a browser, run the app, call checklist or "
                 "re-run tests; Validate already verified correctness and unit tests. "
                 "USE THE CHECKLIST TOOL only when there IS a visual surface: call "
                 "checklist(domain) for the target kind (web, mobile-app, app, "
                 "game-2d, game-3d, 3d, api, cli, media) and check its named "
                 "failure modes — e.g. z-fighting and character fidelity for 3D "
                 "games, collisions and game feel for games. TEST APPROPRIATELY FOR THE SURFACE: "
                 "a browser for web pages and web games, a simulator/emulator for "
                 "mobile, captured frames for animation/video/games, the real "
                 "output for CLI/audio/data. THE TEST STRATEGY (test_strategy in "
                 "the ticket) AND THE REVIEW CONTEXT NAME THE METHOD — when either "
                 "says how to test (Chrome DevTools, Playwright, a simulator, a "
                 "script, anything), follow it. When neither names one, web "
                 "surfaces default to a HEADLESS browser (Chrome/Chromium via "
                 "chrome-devtools, Playwright or puppeteer from your shell) "
                 "against the running app — capture screenshots to disk and judge "
                 "from the page text, console and eval. If the ticket has no "
                 "visual surface, complete stating so. Say what is wrong in words "
                 "in send_back; attach evidence with attach(path, note).",
    },
    "security": {
        "title": "Security",
        "exits": ("complete", "send_back", "notify", "error"),
        "tools": ("read", "list", "search", "web"),
        "brief": "You audit the change for security: secrets, injection, "
                 "unsafe defaults, exposed surfaces. Send back anything unsafe.",
    },
    "visualqa": {
        "title": "Visual QA",
        "exits": ("complete", "send_back", "attach", "error"),
        "tools": ("read", "list", "search", "shell", "web"),
        "brief": "You look at the rendered change and judge it visually. FAST "
                 "PATH — NO VISUAL SURFACE: if the plan marks skip-visual or there "
                 "is nothing rendered to look at, complete immediately with \"no "
                 "visual surface — nothing to review\" (no browser, no checklist, no "
                 "tests). TEST APPROPRIATELY FOR THE SURFACE and follow the TEST STRATEGY or "
                 "Context when either names a method; with none named, use a "
                 "headless browser from your shell for web surfaces. Capture "
                 "screenshots to disk and attach them (attach path, note) as "
                 "evidence; flag anything clipped, blank or gibberish.",
    },
    "integrate": {
        "title": "Integrate",
        "exits": ("complete", "send_back", "give_up", "file_ticket", "notify", "error"),
        "tools": ("read", "write", "list", "search", "shell"),
        "brief": "You land the finished work: merge the lane's work into the "
                 "mainline in dependency order, and verify the combined tree "
                 "works — not each change alone.",
    },
    "retro": {
        "title": "Retro",
        "exits": ("complete", "file_ticket", "notify", "error"),
        "tools": ("read", "list", "search"),
        "brief": "You write the retrospective for this batch: what worked, "
                 "what failed, and the one change worth making next time.",
    },
    "deploy": {
        "title": "Deploy",
        "exits": ("complete", "give_up", "file_ticket", "notify", "error"),
        "tools": ("read", "list", "search", "shell"),
        "brief": "You deploy the integrated work using the project's own "
                 "deploy path, and confirm it is live.",
    },
    "release-pr": {
        "title": "Release PR",
        "exits": ("complete", "give_up", "file_ticket", "notify", "error"),
        "tools": ("read", "list", "search", "shell"),
        "brief": "You open the release pull request from the integrated "
                 "work, with a summary of what ships and its evidence.",
    },
}


#: The default powerset for a role the lib does not know (owner, 2026-12-16:
#: "everything is a harness — we just tell the agent, it's just like typing it
#: in chat"). ROLES seeds the standing briefs and tuned powers for the named
#: roles; an unnamed one is still a harness session — the full mechanical set
#: (file + shell tools, the report/give-up exits) and a brief that says the
#: project's own guide is the authority. The registry is a seed, not a gate.
_DEFAULT_TOOLS: Tuple[str, ...] = ("read", "write", "list", "search", "shell")
_DEFAULT_EXITS: Tuple[str, ...] = ("complete", "give_up", "file_ticket", "notify", "error")
_DEFAULT_BRIEF = (
    "Do what this station names, in the bound project folder, the way the "
    "project's own guide (CLAUDE.md / AGENTS.md) says; absent one, the "
    "obvious move. The exit is a TOOL CALL — put the report in the call; "
    "give_up only for a CRITICAL blocker; file_ticket / notify when they apply."
)


def _role(role: str) -> Dict[str, Any]:
    try:
        return ROLES[role]
    except KeyError:
        return {
            "title": role.replace("-", " ").replace("_", " ").title(),
            "exits": _DEFAULT_EXITS,
            "tools": _DEFAULT_TOOLS,
            "brief": _DEFAULT_BRIEF,
        }


class Station:
    """A tuned (or default) station: a callable step, `work -> result dict`.

    Calling it runs one harness session — the role's brief (from the project's
    `briefs/<role>.md` when present, else the built-in standing brief), the
    extra instructions from the decorating function's docstring, the role's
    exits and tools. The result is the harness dict: the exit payload plus
    ``exit``, ``steps``, ``usage`` and ``trace``.
    """

    def __init__(
        self,
        fn: Optional[Callable[..., Any]] = None,
        *,
        role: str,
        name: Optional[str] = None,
        model: Any = "default",
        brief_file: Optional[str] = None,
        tools: Optional[Iterable[Any]] = None,
        exits: Optional[Iterable[str]] = None,
        project: str = ".",
        before: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
        after: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
        max_steps: Optional[int] = None,
        max_duration: Optional[float] = None,
    ) -> None:
        preset = _role(role)
        self.role = role
        self.name = name or (fn.__name__ if fn else role)
        self.title = preset["title"]
        self.fn = fn
        self.model = model
        self.model_explicit = model != "default"
        self.max_steps = max_steps
        self.max_duration = max_duration
        self.brief_file = brief_file
        self.tools = tuple(tools) if tools is not None else tuple(preset["tools"])
        chosen_exits = tuple(exits) if exits is not None else tuple(preset["exits"])
        resolve_definitions(chosen_exits)  # fail early on an unknown exit
        self.exits = chosen_exits
        self.project = project
        self.before = before
        self.after = after
        self.instructions = (inspect.getdoc(fn) or "") if fn else ""
        self._globals = fn.__globals__ if fn else {}
        self._module_dir = (
            Path(fn.__globals__.get("__file__", ".")).resolve().parent
            if fn and fn.__globals__.get("__file__")
            else Path.cwd()
        )
        setattr(self, "__circuitflow_station__", {
            "name": self.name, "role": role, "title": self.title,
            "exits": list(self.exits), "brief_file": brief_file,
            "instructions": self.instructions,
            "before": getattr(before, "__name__", None),
            "after": getattr(after, "__name__", None),
        })

    def __call__(self, work: Dict[str, Any], *, project: Optional[Any] = None,
                 brief_root: Optional[Any] = None,
                 model: Any = None, max_steps: Optional[int] = None,
                 max_duration: Optional[float] = None,
                 extra_tools: Optional[Iterable[Any]] = None) -> Dict[str, Any]:
        current: Dict[str, Any] = work
        if self.before is not None:
            prepared = self.before(current)
            if prepared is not None:
                current = prepared
        root = Path(project).expanduser() if project is not None else None
        brief: Optional[str] = None
        brief_file = self.brief_file
        if brief_file is None:
            # The project's own brief is the supplied source of truth — even
            # when a factory lane runs in a worktree (which does not carry
            # untracked briefs from the main project folder).
            roots = []
            if brief_root is not None:
                roots.append(Path(brief_root).expanduser())
            if root is not None:
                roots.append(root)
            for candidate_root in roots:
                candidate = candidate_root / "briefs" / ("%s.md" % self.role)
                if candidate.is_file():
                    brief_file = str(candidate)
                    break
        if brief_file is None:
            brief = _role(self.role)["brief"]
        # A harness session over the decorating function (its globals carry
        # CONFIG/model resolution); a default station has no function, so
        # borrow this module's globals with a placeholder-shaped callable.
        target = self.fn or _default_target(self.role)
        minutes = max_duration if max_duration is not None else self.max_duration
        _log.info("station %s (%s) start ticket=%s", self.name, self.role, current.get("id"))
        runner = _harness(
            model=self._effective_model(model),
            brief=brief,
            brief_file=brief_file,
            context=self.instructions or None,
            tools=list(self.tools) + list(extra_tools or []),
            exits=list(self.exits),
            project=str(root) if root is not None else self.project,
            max_steps=max_steps if max_steps is not None else (self.max_steps or 20),
            duration=(minutes * 60.0) if minutes else None,
        )(target)  # type: ignore[arg-type]
        result = runner(current)
        if self.after is not None:
            checked = self.after(result)
            if checked is not None:
                result = checked
        _log.info("station %s (%s) exit=%s ticket=%s", self.name, self.role,
                  result.get("exit") if isinstance(result, dict) else "?", current.get("id"))
        _log.debug("station %s summary: %s", self.name,
                   str(result.get("summary") or "")[:160] if isinstance(result, dict) else "")
        return result  # type: ignore[return-value]

    def _effective_model(self, override: Any = None) -> Any:
        # The plant's model wins unless this station declared its own; a
        # default station has no user module globals to resolve "default"
        # from, so the process-configured binding is the fallback.
        chosen = override if (override is not None and not self.model_explicit) else self.model
        if isinstance(chosen, str) and chosen == "default":
            try:
                from .models.registry import get as _configured_model

                return _configured_model("default")
            except Exception:
                return chosen
        if isinstance(chosen, str) and isinstance(self._globals.get("CONFIG"), dict):
            # This station's own file CONFIG binds the name (a tuned
            # station's `model="claude-code"` included).
            from .models.registry import resolve as _resolve_model

            return _resolve_model(chosen, self._globals, self.name)
        return chosen

    def spec(self) -> Dict[str, Any]:
        return dict(getattr(self, "__circuitflow_station__"))


def _default_target(role: str) -> Callable[..., Any]:
    def _station(work: Dict[str, Any]) -> Dict[str, Any]:
        return work
    _station.__name__ = role
    return _station


def station(
    _fn: Optional[Callable[..., Any]] = None,
    *,
    role: str,
    name: Optional[str] = None,
    model: Any = "default",
    brief_file: Optional[str] = None,
    tools: Optional[Iterable[Any]] = None,
    exits: Optional[Iterable[str]] = None,
    project: str = ".",
    before: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
    after: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
    max_steps: Optional[int] = None,
    max_duration: Optional[float] = None,
) -> Any:
    """Declare a tuned station. `role=` selects the powers; the function name
    is the station's name; its docstring is the extra instructions."""

    def decorate(fn: Callable[..., Any]) -> Station:
        return Station(
            fn, role=role, name=name, model=model, brief_file=brief_file,
            tools=tools, exits=exits, project=project, before=before, after=after,
            max_steps=max_steps, max_duration=max_duration,
        )

    return decorate(_fn) if _fn is not None else decorate


def make_station(role: str, **overrides: Any) -> Station:
    """The default station for a role (what a role name in a pipeline means)."""
    return Station(role=role, name=role, **overrides)


def resolve_station(item: Any) -> Callable[..., Dict[str, Any]]:
    """A pipeline entry -> the callable that runs one step of a lane.

    A role name uses that role's default station; a `Station` is itself; any
    other callable is used as-is (a plain function is a station whose work is
    the function — the factory's tests and escape hatches rely on this).
    """
    if isinstance(item, str):
        return make_station(item)
    if isinstance(item, Station) or callable(item):
        return item
    raise TypeError(
        "pipeline entries are role names, @station functions, or callables — got %r" % (item,)
    )


def station_key(item: Any, resolved: Callable[..., Any]) -> str:
    """The name loopbacks and the trail refer to a pipeline entry by."""
    if isinstance(resolved, Station):
        return resolved.name
    if isinstance(item, str):
        return item
    return getattr(resolved, "__name__", "station")


def move_to_lane_station(to_list: str = "") -> Callable[[Dict[str, Any]], Dict[str, Any]]:
    """A station whose completion parks the ticket in a named lane: the plant
    hears ``exit: "route"``, moves the ticket onto ``to_list`` and ends the
    pass — explicit parking without work (owner, 2026-12-16: a custom lane
    becomes part of the pipeline). The canvas's Route-to-lane node compiles
    to this; the audit trail carries the hop row the plant appends."""
    def route_to_lane(work: Dict[str, Any]) -> Dict[str, Any]:
        lane = str(to_list or "").strip()
        if not lane:
            return {"exit": "give_up", "reason": "route-to-lane names no lane"}
        return {"exit": "route", "route": {"to_list": lane},
                "summary": "routed to lane %s" % lane}
    route_to_lane.__name__ = "route_to_lane"
    return route_to_lane
