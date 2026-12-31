"""The harness layer: a session's context economics.

Pure decisions, no I/O and no model calls — the loop above this package asks
the questions (should we compact? where do we cut? is this summary usable?)
and performs the work. That split is what lets every rule here be unit-tested
in milliseconds and shared with the editor's own harness.
"""

from __future__ import annotations

from .compaction import (
    COMPACT_AT,
    COMPACT_TO,
    MAX_FAILURES,
    MIN_TAIL_TURNS,
    NUDGE,
    REQUIRED_HEADINGS,
    SUMMARY_RULES,
    SUMMARY_TEMPLATE,
    Compaction,
    Plan,
    Verdict,
    apply_compaction,
    build_compaction,
    build_ledger,
    build_requests,
    headings_filled,
    plan_compaction,
    render_snapshot,
    should_compact,
    summary_instruction,
    trigger_for_window,
    validate_summary,
)
from .tokens import (
    CHARS_PER_TOKEN,
    MAX_RESULT_CHARS,
    MAX_TRACE_CHARS,
    SMALL_RESULT_CHARS,
    cap_result,
    estimate_text,
    estimate_tokens,
    messages_tokens,
)
from .api import harness
from .exit import (
    ALL as EXIT_OPERATIONS,
    DEFAULT_NAMES as DEFAULT_EXITS,
    Exit,
    ExitDefinition,
    contract as exit_contract,
    resolve_definitions,
)
from .session import MissingExit, Session, SessionResult
from .tools import GROUPS, Workspace, build_tools, expand_grants
from .trim import KEEP_LAST_RESULTS, trim_results
from .window import (
    ASSUMED_APPLE,
    ASSUMED_CLOUD,
    ASSUMED_LOCAL,
    Window,
    assumed_window,
    history_budget,
    resolve_window,
)

__all__ = [
    "ASSUMED_APPLE",
    "ASSUMED_CLOUD",
    "ASSUMED_LOCAL",
    "CHARS_PER_TOKEN",
    "COMPACT_AT",
    "COMPACT_TO",
    "Compaction",
    "DEFAULT_EXITS",
    "EXIT_OPERATIONS",
    "Exit",
    "ExitDefinition",
    "KEEP_LAST_RESULTS",
    "MAX_FAILURES",
    "MAX_RESULT_CHARS",
    "MAX_TRACE_CHARS",
    "GROUPS",
    "MIN_TAIL_TURNS",
    "MissingExit",
    "NUDGE",
    "Plan",
    "Session",
    "SessionResult",
    "REQUIRED_HEADINGS",
    "SMALL_RESULT_CHARS",
    "SUMMARY_RULES",
    "SUMMARY_TEMPLATE",
    "Verdict",
    "Window",
    "Workspace",
    "apply_compaction",
    "build_tools",
    "assumed_window",
    "build_compaction",
    "build_ledger",
    "build_requests",
    "cap_result",
    "expand_grants",
    "estimate_text",
    "estimate_tokens",
    "exit_contract",
    "harness",
    "headings_filled",
    "history_budget",
    "messages_tokens",
    "plan_compaction",
    "render_snapshot",
    "resolve_definitions",
    "resolve_window",
    "should_compact",
    "summary_instruction",
    "trim_results",
    "trigger_for_window",
    "validate_summary",
]
