"""Quality checklists for the kinds of things a factory builds.

Mirrors Circuitry's `factory.checklist` data: concrete common-defect checks
for web, mobile apps, desktop apps, 2D/3D games, 3D scenes, APIs, CLIs and
media. Stations pull the relevant one on demand with the `checklist(domain)`
tool instead of carrying every domain's checks in every prompt; the ticket
turn carries a suggested domain hint derived from the ticket text.

Pure data + pure functions (stdlib only) so stations, the spec splitter and
the contract tests can all use it without a model or a project.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

CHECKLIST_IDS = (
    "web", "mobile-app", "app", "game-2d", "game-3d", "3d", "api", "cli", "media", "docs",
)

FACTORY_CHECKLISTS: List[Dict[str, Any]] = [
    {
        "id": "web",
        "title": "Web page / web app",
        "when": "A website, web app, landing page, dashboard or any browser-rendered UI.",
        "items": [
            "Layout at the target viewport(s): no clipping, overlap, horizontal scroll or content hidden under sticky headers; holds at narrow widths.",
            "Typography, contrast, spacing and hierarchy are readable and intentional; nothing looks like an unstyled fallback.",
            "Every visible state exists and reads correctly: loading, empty, error, success, disabled — no lorem ipsum, placeholder or broken image.",
            "Interactions work: buttons, links, forms, navigation, keyboard/focus, escape/close, validation messages; state survives reload where expected.",
            "Console and network are clean: no errors, failed requests, missing assets/fonts or mixed content.",
            "Assets, icons, fonts and links load and resolve; page metadata/favicon correct where in scope.",
            "Content matches the spec/reference (copy, counts, labels) — not shortened, stubbed or a stand-in.",
            "Accessibility basics: labels, focus order, alt text, semantic controls, contrast.",
            "No layout jump on load; animations do not hide content; interactions feel responsive.",
        ],
    },
    {
        "id": "mobile-app",
        "title": "Mobile app (iOS / Android)",
        "when": "A native app tested in a simulator/emulator or on a device.",
        "items": [
            "Builds and launches in the simulator/emulator/device target the project names; cold launch reaches the main screen without a crash.",
            "Navigation, back, modals and deep links behave per platform conventions; state survives background/foreground and rotation where expected.",
            "Touch targets, safe areas/notches, keyboard avoidance, scrolling and gestures work; no clipped text on the smallest target device.",
            "Loading, empty, error, offline and permission-denied states exist; failed requests retry or explain cleanly.",
            "Permissions are requested at the right time with a clear reason; denial leaves the rest of the app usable where possible.",
            "Lists scroll smoothly; images/assets load; light/dark appearance contrast holds if supported.",
            "Content matches the spec/reference with realistic data density — no placeholder icons, default cells or dummy records.",
            "No crash/console logs, stuck spinners, leaked timers or duplicate network calls while navigating.",
        ],
    },
    {
        "id": "app",
        "title": "Desktop / general app",
        "when": "A desktop application, installer, Electron/Tauri app or general local application.",
        "items": [
            "Launches/installs with the documented command; first-run state is usable (no missing config, DB or files).",
            "The core workflow completes end to end on realistic input; errors are shown in the UI/CLI, not swallowed.",
            "Window, menus, toolbar and shortcuts behave; resizing, focus, reopen and state persistence work.",
            "Loading, progress, cancel and retry paths work; destructive actions confirm; undo exists where expected.",
            "Data integrity: save/reload, import/export, edge-case and concurrent input handling.",
            "Platform conventions and look: native/responsive controls, assets/fonts render, nothing unstyled or clipped.",
            "Performance is acceptable on a large realistic dataset, not only a toy fixture.",
        ],
    },
    {
        "id": "game-2d",
        "title": "2D game",
        "when": "A 2D game, arcade clone, platformer, puzzle or canvas game.",
        "items": [
            "Every input the spec names works (keyboard/touch/gamepad), responds immediately, leaves no stuck keys or movement; pause/blur behaves.",
            "Collision and hitboxes match the visuals; no unfair hits, tunneling or misses; spawning/despawning is clean.",
            "The core loop is complete: start -> play -> score -> win/lose -> restart; no dead ends or softlocks.",
            "Difficulty, balance and progression match the spec: waves/levels/enemies escalate; it is neither trivially won nor instantly lost.",
            "Sprite and animation fidelity: original art, frames/timings, palette and scale match the reference; no placeholder shapes or stand-ins.",
            "Sound and music play at the right moments, loop cleanly, can be muted; no clipping or overlapping loops.",
            "HUD/readability: score/lives/health visible and correct; canvas scales without blur, clipping or wrong aspect.",
            "Frame rate is stable; no flicker, tearing, jitter or unbounded entity/DOM buildup.",
            "Menus, restart and state transitions reset state properly; high-score/save persists where specified.",
            "Content depth matches the spec (all named modes, levels, enemies and features present) — not a demo stub.",
        ],
    },
    {
        "id": "game-3d",
        "title": "3D game / 3D world",
        "when": "A 3D game, 3D world/level, WebGL/Three.js scene or any 3D interactive experience with characters and gameplay.",
        "items": [
            "No z-fighting or polygon flicker: coplanar faces are offset, depth precision/near-far range are sane, and geometry does not shimmer as the camera moves.",
            "No culling holes, inverted faces, clipping through the ground/walls, or objects popping/vanishing unexpectedly.",
            "Lighting and shadows are consistent: no black/unlit faces, shadow acne, peter-panning, light leaks or blown-out surfaces.",
            "Materials and textures render correctly: no missing/black materials, UV seams/stretching, severe aliasing or missing maps.",
            "Characters/objects look right: proportions, silhouettes, grounding, scale and orientation are consistent; faces/hands/details read at gameplay distance.",
            "Rigs and animations do not explode, jitter, slide, snap to T-pose or clip through the body; movement/pose transitions are smooth.",
            "NOT TOO SIMPLISTIC — compare to the spec/reference: style, detail, assets, environment density and scope match what was asked. Primitive boxes, uncanny characters or a bare demo scene are findings unless the spec asks for them.",
            "Camera and controls: movement/collision works, camera does not clip through walls or invert, sensitivity is sane for mouse/touch/gamepad, and controls lock when a menu is open.",
            "The gameplay loop is complete and fair: start/goal/win/lose/restart/score work; collisions, enemies, interactions and objectives behave; no softlocks.",
            "Performance on the target hardware: stable frame time, no stutter from draw calls/geometry/textures, no memory growth as objects spawn.",
            "HUD/UI/audio are readable, correctly placed, state-accurate and in sync with events.",
            "The build loads cleanly: assets/models/textures are present, no 404s or console errors.",
        ],
    },
    {
        "id": "3d",
        "title": "3D scene / asset",
        "when": "A 3D model, scene, render or asset rather than a playable game.",
        "items": [
            "Camera framing and composition are intentional; the subject fills the frame without accidental cropping.",
            "Geometry is clean: no holes, flipped normals/backfaces, z-fighting, non-manifold junk or stretched UVs.",
            "Materials, textures and lighting look intentional; shadows ground the subject; no acne, leaks or blown highlights.",
            "Scale and proportion are plausible against the reference; contact points sit on the ground with no floating or unintended intersections.",
            "Detail and fidelity match the spec/reference; placeholder primitives or a bare blockout are findings unless asked for.",
            "The exported asset opens and renders correctly in the target pipeline/format.",
        ],
    },
    {
        "id": "api",
        "title": "API / backend",
        "when": "An HTTP API, route handler, webhook, CLI service, database-backed backend or integration.",
        "items": [
            "Contract matches the spec: methods/routes/params/status codes/response shapes and error bodies; validation rejects bad input with a clear message.",
            "Auth and permissions are enforced on every protected path; secrets are not leaked or logged; input is not vulnerable to injection.",
            "Persistence, transactions, idempotency, concurrency and pagination behave; failure paths do not corrupt state.",
            "Logs/metrics are useful; errors are honest failures rather than a 200 with empty/placeholder data.",
            "Real requests against the running service were exercised (not only unit mocks); edge cases from the acceptance are covered.",
        ],
    },
    {
        "id": "cli",
        "title": "CLI / command-line tool",
        "when": "A command-line program, script, flag-driven tool or terminal workflow.",
        "items": [
            "Help/version/examples are accurate; commands and flags parse; exit codes are right (0 success, nonzero on failure); stdout vs stderr is clean.",
            "Bad input, missing files and permission errors explain what to do; no stack traces unless debug is requested; nothing hangs on a prompt.",
            "Output format matches the spec; works with piped/redirected I/O and paths with spaces.",
            "Side effects are safe and idempotent where expected; temp files/resources are cleaned up.",
            "A real invocation against a fixture was run and inspected, not only code reading.",
        ],
    },
    {
        "id": "docs",
        "title": "Docs / documentation / content",
        "when": "Documentation, README, docs site, guides, help/reference pages, changelog or release notes — including consistency when a feature changes behaviour.",
        "items": [
            "Accuracy: every claim matches the current implementation, UI labels, flags, API paths, config keys, versions and limits; no contradiction with the code or another page.",
            "Drift check when a feature changed: grep the docs for renamed/removed features, old commands, screenshots, anchors and env vars; update ALL affected pages/nav/search index, not just the main one — or state explicitly that docs are intentionally out of scope for this ticket.",
            "Completeness gaps — PUBLIC SURFACE ONLY: if this is part of the public API or likely public-facing (users/consumers can see, configure, call or integrate with it), check whether its peers are documented (overview, how-to, reference, help/tooltip, changelog/What's New, README) and fill the gap where the repo expects it. Internal implementation details, private helpers and pure refactors do NOT need docs — note docs intentionally out of scope rather than documenting everything.",
            "Links, anchors, images and cross-references resolve; no stale/renamed pages left behind; redirects/nav/TOC/search stay consistent.",
            "Code samples and commands are copy-paste valid against the current version; expected output matches reality.",
            "Structure and consistency: heading levels, terminology, tone, formatting and naming match neighbouring docs; no placeholder/TODO/lorem text.",
            "BOUNDARY — DO NOT LEAK INTERNALS: public docs must not expose internal notes, private architecture/runbooks, internal endpoints or flags, secrets/tokens, staff-only procedures or personal data. If existing docs contain them, flag for removal; do not add internal workings just to document a change.",
            "Rendered check where it is a docs site: layout, code blocks, tables and images render cleanly at narrow widths without overflow or clipped content.",
        ],
    },
    {
        "id": "media",
        "title": "Media / animation / document",
        "when": "Audio, video, animation, generated document, report, slide or chart.",
        "items": [
            "Plays/opens in the target player or viewer; duration, aspect, fps and format match the spec; audio and video stay in sync.",
            "Inspect key moments (start, middle, transitions, end) — frames or pages — not just the first frame; no blank, clipped or overlapping content.",
            "Audio levels are balanced, no clipping, silence gaps or broken loops; mute/volume works where applicable.",
            "Text, captions and labels are readable, correctly timed and placed; no typos or placeholders.",
            "Content is complete and faithful to the reference/spec; transitions and animation are smooth; nothing missing from the named sections.",
        ],
    },
]

_ALIASES = {
    "website": "web", "web-app": "web", "web-page": "web", "frontend": "web",
    "front-end": "web", "ui": "web", "mobile": "mobile-app", "ios": "mobile-app",
    "android": "mobile-app", "phone-app": "mobile-app", "ios-app": "mobile-app",
    "android-app": "mobile-app", "simulator": "mobile-app", "desktop": "app",
    "desktop-app": "app", "electron": "app", "application": "app",
    "2d-game": "game-2d", "3d-game": "game-3d", "3d-world": "game-3d",
    "webgl": "game-3d", "three.js": "game-3d", "threejs": "game-3d",
    "3d-scene": "3d", "3d-model": "3d", "model": "3d", "scene": "3d",
    "backend": "api", "server": "api", "endpoint": "api", "rest": "api",
    "graphql": "api", "webhook": "api", "command": "cli", "terminal": "cli",
    "docs": "docs", "documentation": "docs", "readme": "docs", "guide": "docs",
    "tutorial": "docs", "changelog": "docs", "release-notes": "docs",
    "manual": "docs", "help-page": "docs", "docs-site": "docs",
    "audio": "media", "video": "media", "animation": "media",
    "document": "media", "chart": "media",
}


def _norm(query: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[_/]+", "-", str(query or "").strip().lower()))


def resolve_checklist(query: str) -> Optional[Dict[str, Any]]:
    q = _norm(query)
    if not q:
        return None
    for checklist in FACTORY_CHECKLISTS:
        if checklist["id"] == q:
            return checklist
    target = _ALIASES.get(q)
    if target is None:
        squashed = re.sub(r"[\s-]+", "", q)
        for alias, value in _ALIASES.items():
            if re.sub(r"[\s-]+", "", alias) == squashed:
                target = value
                break
    if target:
        return next((c for c in FACTORY_CHECKLISTS if c["id"] == target), None)
    words = [w for w in q.split(" ") if len(w) >= 3]
    if not words:
        return None
    hits = [
        c for c in FACTORY_CHECKLISTS
        if all(w in ("%s %s %s" % (c["id"], c["title"], c["when"])).lower() for w in words)
    ]
    return hits[0] if len(hits) == 1 else None


def _available() -> List[Dict[str, str]]:
    return [{"domain": c["id"], "title": c["title"], "when": c["when"]} for c in FACTORY_CHECKLISTS]


def checklist_result(query: str = "") -> Dict[str, Any]:
    """The tool's object answer: index when no domain, checklist for one."""
    q = _norm(query)
    if not q:
        return {
            "available": _available(),
            "hint": "Call checklist(domain) with the kind of thing being tested — e.g. \"game-3d\", \"web\", \"mobile-app\".",
        }
    if q in ("game", "games"):
        return {"error": "game is ambiguous — use \"game-2d\" or \"game-3d\".", "available": _available()}
    found = resolve_checklist(q)
    if not found:
        return {"error": "No checklist for %r." % query, "available": _available()}
    lines = [
        "%s — %s" % (found["title"], found["when"]),
        "",
        *("%d. %s" % (i + 1, item) for i, item in enumerate(found["items"])),
        "",
        "Check each item against what you actually observed and cite the evidence. Items that do not apply may be marked not applicable with the reason; a real defect is a finding, not a note.",
    ]
    return {"domain": found["id"], "title": found["title"], "checklist": "\n".join(lines)}


def render_checklist(query: str = "") -> str:
    """The text answer stations see from the `checklist` tool."""
    result = checklist_result(query)
    if result.get("checklist"):
        return result["checklist"]
    lines = [result.get("error") or result.get("hint") or "Available checklists:"]
    for item in result.get("available") or []:
        lines.append("- %s: %s — %s" % (item["domain"], item["title"], item["when"]))
    return "\n".join(lines)


_SUGGEST_RULES = [
    ("game-3d", r"\b(3d game|3d world|webgl|three\.?js|babylon|unity|godot|unreal|polygon|z-?fight|z-?flicker|3d character|character model|fps game|shooter|3d platformer|voxel)\b"),
    ("game-2d", r"\b(2d game|space invader|arcade|platformer|puzzle game|canvas game|sprite|pixel art|pong|tetris|snake game|breakout|galaga|pac-?man)\b"),
    ("game-2d", r"\b(game loop|power-?up|hitbox|collision|waves? of enemies|high score)\b"),
    ("3d", r"\b(3d model|3d scene|3d asset|gltf|glb|blender|shader|mesh|geometry|rendered scene)\b"),
    ("web", r"\b(web ?page|website|landing page|html|css|front-?end|web app|responsive|browser ui|dashboard)\b"),
    ("mobile-app", r"\b(ios|android|iphone|ipad|mobile app|simulator|emulator|swiftui|kotlin|react native|flutter|expo)\b"),
    ("app", r"\b(desktop app|electron|tauri|macos app|windows app|menu bar app|installer|native app)\b"),
    ("api", r"\b(api|endpoint|rest|graphql|webhook|backend|server route|database schema|migration|auth)\b"),
    ("cli", r"\b(cli|command[- ]line|terminal command|argv|subcommand|flag parsing)\b"),
    ("docs", r"\b(docs?|documentation|readme|changelog|release notes|what'?s new|guide|tutorial|manual|help page|docs? site|reference page|copy edit|typo)\b"),
    ("media", r"\b(audio|soundtrack|music|video|animation|ffmpeg|render frames|chart|report|document|pdf|slide)\b"),
]
_RULES = [(name, re.compile(pattern, re.IGNORECASE)) for name, pattern in _SUGGEST_RULES]


def suggest_checklists(text: str) -> List[str]:
    """Small hint of which checklists fit the ticket text (never mandatory)."""
    s = str(text or "")
    if not s.strip():
        return []
    out: List[str] = []
    for name, pattern in _RULES:
        if name not in out and pattern.search(s):
            out.append(name)
    if re.search(r"\b(game|player|enemy|level|spawn)\b", s, re.IGNORECASE):
        if "game-2d" not in out and "game-3d" not in out:
            out.extend(["game-2d", "game-3d"])
    if "game-3d" in out and "3d" in out and re.search(r"\b(game|player|gameplay|enemy|level)\b", s, re.IGNORECASE):
        out.remove("3d")
    return out[:3]


__all__ = [
    "CHECKLIST_IDS", "FACTORY_CHECKLISTS", "resolve_checklist", "checklist_result",
    "render_checklist", "suggest_checklists",
]
