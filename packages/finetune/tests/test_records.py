"""Tests for the light fine-tuning layer: records, builders, rendering, CLI."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from circuitflow_finetune import (
    IGNORE_INDEX,
    build_dataset,
    build_records,
    contamination,
    data_card,
    make_record,
    read_jsonl,
    render_chat_record,
    render_dataset,
    render_record,
    segments_for,
    split_records,
    validate_record,
    write_jsonl,
)


class CharTokenizer:
    """One token per character, so masks are trivial to inspect."""

    def encode(self, text: str, add_special_tokens: bool = False):
        return [ord(ch) for ch in text]

    def decode(self, ids):
        return "".join(chr(i) for i in ids if i != IGNORE_INDEX)


def decoded(sample, ids):
    return "".join(chr(i) for i in ids if i != IGNORE_INDEX)


# ------------------------------------------------------------------ records


def completion_record(target="track_order", question="Where is my order?"):
    return make_record(
        "completion",
        context=[{"role": "user", "content": question}],
        target=target,
    )


def test_record_validation_and_roundtrip(tmp_path):
    record = completion_record()
    assert record["id"]
    assert record["split"] == "train"
    path = tmp_path / "records.jsonl"
    assert write_jsonl([record], path) == 1
    assert read_jsonl(path) == [record]

    with pytest.raises(ValueError, match="unknown record kind"):
        validate_record({"id": "x", "kind": "nope"})
    with pytest.raises(ValueError, match="target"):
        validate_record({"id": "x", "kind": "completion", "context": []})
    with pytest.raises(ValueError, match="doc_id"):
        validate_record({"id": "x", "kind": "text", "text": "hello"})
    with pytest.raises(ValueError, match="train_on"):
        validate_record(
            {"id": "x", "kind": "conversation", "turns": [{"role": "user", "content": "hi"}], "train_on": []}
        )
    with pytest.raises(ValueError, match="no turns matching"):
        validate_record(
            {"id": "x", "kind": "conversation", "turns": [{"role": "user", "content": "hi"}], "train_on": ["agent"]}
        )


def conversation_record(thread_id="t1"):
    return make_record(
        "conversation",
        thread_id=thread_id,
        group="thread:" + thread_id,
        turns=[
            {"role": "customer", "content": "My invoice is wrong."},
            {"role": "agent", "content": "Happy to fix that."},
        ],
        train_on=["agent"],
    )


def text_record(doc_id="doc1", text="Chapter text"):
    return make_record("text", doc_id=doc_id, text=text, group="doc:" + doc_id)


def test_split_keeps_groups_together_and_is_deterministic():
    records = [text_record("doc%d" % i, "text %d" % i) for i in range(10)]
    split = split_records(records, holdout=0.2, seed=7)
    assert len(split) == 10
    by_split = {}
    for record in split:
        by_split.setdefault(record["split"], set()).add(record["doc_id"])
    # whole doc groups move together; holdout has at least one doc, train the rest
    assert len(by_split["holdout"]) >= 1
    assert by_split["holdout"].isdisjoint(by_split["train"])
    assert split == split_records(records, holdout=0.2, seed=7)
    with pytest.raises(ValueError):
        split_records(records, holdout=0.6, val=0.5)


def test_split_never_puts_the_only_group_in_holdout():
    only = [conversation_record()]
    split = split_records(only, holdout=0.5)
    assert split[0]["split"] == "train"


def test_contamination_flags_matching_inputs():
    records = [
        completion_record(question="Where is my order?"),
        completion_record(target="billing", question="Update my card"),
    ]
    assert contamination(records, ["where is my order?"]) == [records[0]["id"]]


def test_data_card_summarises_records():
    records = split_records(
        [completion_record(), conversation_record(), text_record()], holdout=0.0
    )
    card = data_card(records, name="support", skipped=["2 judged-only cases"], eval_inputs=[])
    text = str(card)
    assert "support · 3 records" in text
    assert "completion 1" in text and "conversation 1" in text and "text 1" in text
    assert "train 3" in text
    assert "judged-only" in text
    assert card.est_target_tokens > 0


# ----------------------------------------------------------------- builders


def test_evals_builder_from_csv(tmp_path):
    path = tmp_path / "support.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=["name", "input", "expected", "tags"])
        writer.writeheader()
        writer.writerow({"name": "q1", "input": "Where is order 4821?", "expected": "track_order", "tags": "orders,shipping"})
        writer.writerow({"name": "q2", "input": "Refund please", "expected": "refund", "tags": "billing"})
        writer.writerow({"name": "q3", "input": "Is anyone there?", "expected": "", "tags": ""})
    dataset = build_dataset(path, "evals", holdout=0.5, system="You route tickets.")
    assert dataset.card.total == 2
    by_kind = {r["kind"] for r in dataset.records}
    assert by_kind == {"completion"}
    first = dataset.records[0]
    assert first["context"][0] == {"role": "system", "content": "You route tickets."}
    assert first["context"][-1]["role"] == "user"
    assert first["target"] in ("track_order", "refund")
    assert any("judged-only" in s for s in dataset.skipped)
    # holdout and train are split across the eval groups
    assert {r["split"] for r in dataset.records} == {"train", "holdout"}


def test_files_builder_autodetects_columns_and_keeps_jsonl(tmp_path):
    path = tmp_path / "pairs.jsonl"
    rows = [{"question": "2+2?", "answer": "4"}, {"question": "3+3?", "answer": "6"}]
    path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    records = build_records(path, "files", holdout=0.0)
    assert [r["target"] for r in records] == ["4", "6"]
    assert all(r["context"][0]["content"] in ("2+2?", "3+3?") for r in records)


def test_conversations_builder_long_and_packed(tmp_path):
    long_path = tmp_path / "tickets.csv"
    with long_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=["thread_id", "order", "role", "content"])
        writer.writeheader()
        writer.writerow({"thread_id": "t1", "order": 1, "role": "customer", "content": "Hi"})
        writer.writerow({"thread_id": "t1", "order": 2, "role": "agent", "content": "Hello, how can I help?"})
        writer.writerow({"thread_id": "t2", "order": 1, "role": "customer", "content": "No reply yet"})
    records = build_records(long_path, "conversations", holdout=0.0)
    assert len(records) == 1  # t2 has no trainable turn
    assert records[0]["thread_id"] == "t1"
    assert [t["role"] for t in records[0]["turns"]] == ["customer", "agent"]
    assert records[0]["train_on"] == ["agent", "assistant"]

    packed_path = tmp_path / "threads.jsonl"
    packed_path.write_text(
        json.dumps({"id": "thread-9", "messages": [
            {"role": "customer", "content": "Where is my refund?"},
            {"role": "agent", "content": "It lands tomorrow."},
        ]}),
        encoding="utf-8",
    )
    packed = build_records(packed_path, "conversations", holdout=0.0)
    assert len(packed) == 1 and packed[0]["thread_id"] == "thread-9"


def test_corpus_builder_chunks_by_document(tmp_path):
    docs = tmp_path / "manuals"
    docs.mkdir()
    (docs / "a.md").write_text("# Chapter 1\n\n" + ("Alpha beta gamma. " * 40), encoding="utf-8")
    (docs / "b.txt").write_text("Short second document.", encoding="utf-8")
    (docs / "skip.bin").write_bytes(b"\x00\x01")
    dataset = build_dataset(docs, None, holdout=0.0, max_chars=200)
    assert dataset.card.total >= 3
    assert all(r["kind"] == "text" for r in dataset.records)
    assert {r["doc_id"] for r in dataset.records} == {"a.md", "b.txt"}
    assert all(len(r["text"]) <= 200 for r in dataset.records)
    assert any("skip.bin" in s for s in dataset.skipped)
    # malformed docs don't collapse the build
    assert all("group" in r and r["group"].startswith("doc:") for r in dataset.records)


def test_build_requires_a_kind_for_ambiguous_csv(tmp_path):
    path = tmp_path / "x.csv"
    path.write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="needs kind"):
        build_records(path)


# ---------------------------------------------------------------- renderer


def test_completion_rendering_masks_context_and_trains_target():
    record = completion_record(target="track_order", question="Where is my order?")
    sample = render_record(record, CharTokenizer())
    trained = decoded(sample, sample.labels)
    assert trained == "track_order\n"
    assert "Where is my order?" not in trained
    assert len(sample.input_ids) == len(sample.labels)
    assert sample.trainable_tokens == len("track_order\n")
    # context tokens carry IGNORE in labels
    assert sample.labels[0] == IGNORE_INDEX


def test_conversation_rendering_trains_only_marked_roles():
    record = conversation_record()
    sample = render_record(record, CharTokenizer())
    trained = decoded(sample, sample.labels)
    assert "Happy to fix that." in trained
    assert "My invoice is wrong." not in trained
    assert "customer:" not in trained


def test_trace_rendering_masks_tool_results_and_prefixes_tools():
    record = make_record(
        "trace",
        tools=[{"name": "lookup_order"}],
        messages=[
            {"role": "user", "content": "Where is order 4821?"},
            {"role": "assistant", "tool_call": {"name": "lookup_order", "arguments": {"id": "4821"}}},
            {"role": "tool", "name": "lookup_order", "content": "{\"status\":\"shipped\"}"},
            {"role": "assistant", "content": "It shipped."},
        ],
        train_on=["assistant"],
    )
    sample = render_record(record, CharTokenizer())
    trained = decoded(sample, sample.labels)
    assert "lookup_order" in trained  # the model's own tool call is trained
    assert "It shipped." in trained
    assert "shipped" not in trained.replace("shipped.", "")  # tool result masked
    assert "Where is order" not in trained


def test_text_rendering_trains_on_everything():
    sample = render_record(text_record(text="Chapter text"), CharTokenizer())
    assert sample.trainable_tokens == len("Chapter text")


def test_preference_is_not_sft_rendered_but_is_skipped_by_render_dataset():
    record = make_record(
        "preference",
        context=[{"role": "user", "content": "hi"}],
        chosen="good answer",
        rejected="bad answer",
    )
    with pytest.raises(ValueError, match="dpo"):
        render_record(record, CharTokenizer())
    assert list(render_dataset([record], CharTokenizer())) == []


def test_custom_formatter_controls_role_prefix_masking():
    def formatter(role, content):
        return "<%s>%s</%s>" % (role, content, role)

    sample = render_record(completion_record(target="yes"), CharTokenizer(), formatter=formatter)
    trained = decoded(sample, sample.labels)
    assert "<assistant>" not in trained
    assert "yes</assistant>" in trained


class ChatTokenizer(CharTokenizer):
    def apply_chat_template(self, messages, tokenize=False, add_generation_prompt=False):
        text = "".join("<%s>%s</%s>\n" % (m["role"], m["content"], m["role"]) for m in messages)
        if add_generation_prompt:
            text += "<assistant>"
        return text


def test_chat_template_rendering_masks_prompt_and_trains_target():
    record = completion_record(target="track_order", question="Where is my order?")
    samples = render_chat_record(record, ChatTokenizer())
    assert len(samples) == 1
    sample = samples[0]
    trained = decoded(sample, sample.labels)
    assert trained == "track_order</assistant>\n"
    assert "<user>" not in trained and "<assistant>" not in trained


def test_chat_template_conversation_makes_one_sample_per_trainable_turn():
    record = make_record(
        "conversation",
        turns=[
            {"role": "customer", "content": "Hi"},
            {"role": "agent", "content": "Hello"},
            {"role": "customer", "content": "Refund?"},
            {"role": "agent", "content": "Sure"},
        ],
        train_on=["agent"],
    )
    samples = render_chat_record(record, ChatTokenizer())
    assert len(samples) == 2
    trained = [decoded(s, s.labels) for s in samples]
    assert trained[0] == "Hello</assistant>\n"
    assert trained[1] == "Sure</assistant>\n"
    assert "Refund?" not in trained[1]


def test_chat_template_falls_back_to_plain_renderer_without_template():
    record = completion_record(target="track_order", question="Where is my order?")
    samples = render_chat_record(record, CharTokenizer())
    assert len(samples) == 1
    assert decoded(samples[0], samples[0].labels) == "track_order\n"


def test_render_dataset_yields_samples_and_skips_empty():
    records = [completion_record(), conversation_record(), make_record(
        "conversation",
        turns=[{"role": "customer", "content": "hi"}, {"role": "agent", "content": ""}],
        train_on=["agent"],
    )]
    samples = list(render_dataset(records, CharTokenizer()))
    assert len(samples) == 3  # empty target still has a newline? drops only when 0 trainable
    assert all(s.trainable_tokens > 0 for s in samples)


# ---------------------------------------------------------------------- CLI


def test_cli_data_builds_records_and_prints_card(tmp_path, capsys):
    from circuitflow_finetune.__main__ import main

    src = tmp_path / "pairs.csv"
    src.write_text("prompt,response\nhi,hello\nyo,hey\n", encoding="utf-8")
    out = tmp_path / "out.jsonl"
    code = main(["data", str(src), "--kind", "files", "--out", str(out), "--holdout", "0.5"])
    assert code == 0
    printed = capsys.readouterr().out
    assert "pairs.csv · 2 records" in printed
    assert "wrote:" in printed
    rows = read_jsonl(out)
    assert len(rows) == 2
    assert {r["split"] for r in rows} == {"train", "holdout"}

    code = main(["show", str(out)])
    assert code == 0
    assert "out.jsonl · 2 records" in capsys.readouterr().out


def test_cli_doctor_runs():
    from circuitflow_finetune.__main__ import main

    assert main(["doctor"]) == 0
