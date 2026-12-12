"""The compaction rules: trigger, cut, summary checks, snapshot."""

from __future__ import annotations

from circuitflow.harness import (
    COMPACT_AT,
    MAX_FAILURES,
    apply_compaction,
    build_compaction,
    build_ledger,
    build_requests,
    headings_filled,
    messages_tokens,
    plan_compaction,
    render_snapshot,
    should_compact,
    summary_instruction,
    trigger_for_window,
    validate_summary,
)

GOOD_SUMMARY = """
## Objective
- Ship the triage flow.

## Requirements
- Keep it stdlib-only.

## Decisions
- Compact at 75%.

## Work State
### Completed
- Models and the agent step.

### Active
- The harness.

### Blocked
- (none)

## Next Move
1. Port the loop.
""".strip()


def conversation(turns: int):
    messages = []
    for index in range(turns):
        messages.append({"role": "user", "content": "request %d" % index})
        messages.append({"role": "assistant", "content": "answer %d" % index})
    return messages


# ── The trigger ─────────────────────────────────────────────────────────────


def test_under_the_threshold_it_does_not_compact():
    assert should_compact(100, 1_000) is False


def test_over_the_share_it_compacts():
    assert should_compact(760, 1_000) is True


def test_the_share_is_the_published_one():
    assert COMPACT_AT == 0.75


def test_a_known_window_gives_its_own_ceiling():
    assert should_compact(7_000, 10_000, trigger_tokens=6_000) is True
    assert should_compact(5_000, 10_000, trigger_tokens=6_000) is False


def test_after_the_failure_cap_it_stops_trying():
    assert should_compact(10_000, 1_000, failures=MAX_FAILURES) is False


def test_a_fresh_snapshot_is_not_redone_until_history_grows():
    # Growth below a quarter of the room: a just-made snapshot stays.
    assert should_compact(10_000, 1_000, growth_since_last=100) is False
    assert should_compact(10_000, 1_000, growth_since_last=400) is True


def test_the_window_ceiling_keeps_a_reserve():
    # 128k window: 15% = 19.2k reserved, so the ceiling is 108.8k.
    assert trigger_for_window(128_000, 70_400) == 108_800
    # A small window reserves 16k instead; overhead beyond the history's share
    # comes off the ceiling too (32,768 - 16,000 - 22).
    assert trigger_for_window(32_768, 18_000) == 32_768 - 16_000 - 22
    assert trigger_for_window(32_768, 18_022) == 32_768 - 16_000


# ── The cut ─────────────────────────────────────────────────────────────────


def test_a_conversation_too_short_to_have_an_older_part_is_not_compacted():
    assert plan_compaction(conversation(2), tail_tokens=100_000) is None


def test_the_cut_lands_on_a_turn_boundary():
    messages = conversation(4)
    # The loop accumulates per turn, so measure the tail the same way.
    two_turns = messages_tokens(messages[2:4]) + messages_tokens(messages[4:6])
    plan = plan_compaction(messages, tail_tokens=two_turns)
    assert plan is not None
    assert plan.cut == 4
    assert messages[plan.cut]["role"] == "user"
    assert len(plan.tail) == 4
    assert len(plan.cover) == 4


def test_a_tail_too_small_for_even_one_turn_still_keeps_the_newest():
    plan = plan_compaction(conversation(4), tail_tokens=1)
    assert plan is not None
    assert plan.cut == 6  # everything older is covered, the newest turn stays
    assert len(plan.tail) == 2


def test_a_previous_snapshot_is_never_covered_again():
    messages = [{"role": "system", "content": "older summary"}, *conversation(4)]
    two_turns = messages_tokens(messages[3:5]) + messages_tokens(messages[5:7])
    plan = plan_compaction(messages, tail_tokens=two_turns)
    assert plan is not None
    assert plan.cut == 5
    compacted = apply_compaction(messages, build_compaction(messages, plan, GOOD_SUMMARY))
    assert len(compacted) == 1 + len(plan.tail)
    assert compacted[0] == render_snapshot(GOOD_SUMMARY)


# ── The summary ─────────────────────────────────────────────────────────────


def test_a_summary_without_the_sections_is_refused():
    verdict = validate_summary(
        "The user wants triage. We chose the standard library and nothing else.", 1_000
    )
    assert verdict.ok is False
    assert "shape" in verdict.why


def test_a_too_short_summary_is_refused():
    assert validate_summary("## Objective\n- x", 1_000).ok is False


def test_a_summary_that_is_not_shorter_is_refused():
    long = GOOD_SUMMARY + "\n" + ("- filler line\n" * 400)
    verdict = validate_summary(long, 1_000)
    assert verdict.ok is False
    assert "not shorter" in verdict.why


def test_a_good_summary_is_accepted():
    assert validate_summary(GOOD_SUMMARY, 1_000).ok is True


def test_headings_are_matched_case_insensitively_at_any_level():
    assert headings_filled(GOOD_SUMMARY) is True
    assert headings_filled("## Objective\n## Requirements\n## Decisions\n## Work State") is False


def test_the_instruction_carries_the_template_and_may_merge_an_older_summary():
    text = summary_instruction(previous="## Objective\n- older")
    assert "You MUST use exactly these headings" in text
    assert "## Next Move" in text
    assert "An earlier summary of the OLDER part" in text


# ── The model-free record ───────────────────────────────────────────────────


def test_the_ledger_records_calls_and_dedupes_them():
    messages = [
        {
            "role": "assistant",
            "tool_calls": [
                {"id": "1", "function": {"name": "read", "arguments": '{"path": "a.py"}'}}
            ],
        },
        {"role": "tool", "tool_call_id": "1", "content": "print(1)"},
        {
            "role": "assistant",
            "tool_calls": [
                {"id": "2", "function": {"name": "read", "arguments": '{"path": "a.py"}'}}
            ],
        },
        {"role": "tool", "tool_call_id": "2", "content": "print(1)"},
        {
            "role": "assistant",
            "tool_calls": [
                {"id": "3", "function": {"name": "run", "arguments": '{"command": "pytest"}'}}
            ],
        },
        {"role": "tool", "tool_call_id": "3", "content": "error: 2 failed"},
    ]
    ledger = build_ledger(messages)
    assert "read(path=a.py) → ok ×2" in ledger
    assert "run(command=pytest) → failed" in ledger


def test_every_user_request_is_kept_verbatim_until_the_cap():
    messages = [{"role": "user", "content": "do the thing"}]
    assert build_requests(messages) == "- do the thing"
    many = [{"role": "user", "content": "request %d " % index + "x" * 200} for index in range(20)]
    rendered = build_requests(many)
    assert rendered.startswith("- (earlier requests omitted)")
    assert "request 19" in rendered


# ── Assembling the record ───────────────────────────────────────────────────


def test_a_compaction_measures_its_saving_and_keeps_its_record():
    messages = conversation(6)
    plan = plan_compaction(messages, tail_tokens=messages_tokens(messages[8:10]) + messages_tokens(messages[10:]))
    assert plan is not None
    compaction = build_compaction(messages, plan, GOOD_SUMMARY)
    assert compaction.after_tokens < compaction.before_tokens
    assert compaction.summary == GOOD_SUMMARY
    compacted = apply_compaction(messages, compaction)
    assert compacted[0]["role"] == "system"


def rounds(count: int, size: int = 4_000):
    """A session shape: one request, then many assistant/tool rounds."""
    messages = [{"role": "user", "content": "the original request"}]
    for index in range(count):
        messages.append(
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"id": "c%d" % index, "type": "function", "function": {"name": "read", "arguments": "{}"}}
                ],
            }
        )
        messages.append({"role": "tool", "tool_call_id": "c%d" % index, "content": "x" * size})
    return messages


def test_round_boundaries_cut_between_tool_rounds_and_keep_the_request():
    messages = rounds(6)
    last_round = messages[-2:]
    plan = plan_compaction(
        messages, messages_tokens(last_round), boundaries="assistant", keep_head=1
    )
    assert plan is not None
    assert messages[plan.cut]["role"] == "assistant"
    compaction = build_compaction(messages, plan, GOOD_SUMMARY)
    compacted = apply_compaction(messages, compaction)
    assert compacted[0]["role"] == "system"
    assert compacted[1] == {"role": "user", "content": "the original request"}
    assert compacted[2:] == last_round


def test_round_boundaries_need_more_than_one_round():
    messages = rounds(1)
    assert plan_compaction(messages, 10, boundaries="assistant", keep_head=1) is None
