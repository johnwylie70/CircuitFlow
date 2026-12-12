"""In-turn trimming: shorten the oldest results, never remove a pairing."""

from __future__ import annotations

from circuitflow.harness import messages_tokens
from circuitflow.harness.trim import STUB_PREFIX, trim_results


def tool_exchange(call_id: str, name: str, result: str):
    return [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": call_id, "type": "function", "function": {"name": name, "arguments": '{"path": "a.py"}'}}
            ],
        },
        {"role": "tool", "tool_call_id": call_id, "content": result},
    ]


def transcript(results: int, size: int = 2_000):
    messages = [{"role": "user", "content": "read the files"}]
    for index in range(results):
        messages.extend(tool_exchange("c%d" % index, "read", "x" * size))
    return messages


def test_under_the_trigger_nothing_is_touched():
    messages = transcript(2)
    before = [m.get("content") for m in messages]
    assert trim_results(messages, trigger_tokens=10_000_000, target_tokens=1) == 0
    assert [m.get("content") for m in messages] == before


def test_the_oldest_results_are_shortened_and_the_newest_kept():
    messages = transcript(10)
    shortened = trim_results(messages, trigger_tokens=100, target_tokens=10, keep_last=6)
    tool_messages = [m for m in messages if m["role"] == "tool"]
    assert shortened == 4
    assert all(tool_messages[index]["content"].startswith(STUB_PREFIX) for index in range(4))
    assert all(tool_messages[index]["content"] == "x" * 2_000 for index in range(4, 10))


def test_a_pairing_is_never_broken():
    messages = transcript(8)
    pairs_before = sum(1 for m in messages if m["role"] == "tool")
    trim_results(messages, trigger_tokens=10, target_tokens=1, keep_last=2)
    assert sum(1 for m in messages if m["role"] == "tool") == pairs_before
    answered = {
        call["id"]
        for message in messages
        if message["role"] == "assistant"
        for call in (message.get("tool_calls") or [])
    }
    assert all(
        message["tool_call_id"] in answered
        for message in messages
        if message["role"] == "tool"
    )


def test_a_small_result_is_not_worth_a_stub():
    messages = [{"role": "user", "content": "hi"}]
    messages.extend(tool_exchange("c1", "read", "short"))
    assert trim_results(messages, trigger_tokens=1, target_tokens=0, keep_last=0) == 0


def test_a_very_large_result_keeps_its_head_and_tail():
    messages = transcript(1, size=10_000)
    trim_results(messages, trigger_tokens=1, target_tokens=0, keep_last=0)
    content = next(m for m in messages if m["role"] == "tool")["content"]
    assert "the middle is not kept" in content
    assert content.startswith("x" * 100)
    assert content.endswith("x" * 100)


def test_trimming_stops_once_it_is_under_the_target():
    messages = transcript(10)
    trim_results(messages, trigger_tokens=100, target_tokens=messages_tokens(messages) - 1, keep_last=6)
    # One stub is enough to get under a target just below the current size.
    assert sum(1 for m in messages if m["role"] == "tool" and m["content"].startswith(STUB_PREFIX)) == 1
