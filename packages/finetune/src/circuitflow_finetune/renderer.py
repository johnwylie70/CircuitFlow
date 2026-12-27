"""Renderer: records to tokens, with the loss mask built here — not by the trainer.

The renderer is the only code that knows model families (through the tokenizer
and formatter you pass). It emits ``input_ids`` and ``labels`` where trainable
tokens carry their token id and masked tokens carry ``IGNORE_INDEX`` (-100),
so every trainer backend consumes the same masked geometry.

Any tokenizer object with ``encode(text) -> list[int]`` works (for example a
Hugging Face ``AutoTokenizer``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple

from .records import Record

IGNORE_INDEX = -100


@dataclass
class Segment:
    """A piece of the rendered input: its text and whether it is trained on."""

    text: str
    trainable: bool


@dataclass
class RenderedSample:
    """One tokenised record: inputs and target labels (masked with -100)."""

    id: str
    kind: str
    input_ids: List[int] = field(default_factory=list)
    labels: List[int] = field(default_factory=list)

    @property
    def trainable_tokens(self) -> int:
        return sum(1 for label in self.labels if label != IGNORE_INDEX)


def default_format(role: str, content: str) -> str:
    """The plain, model-neutral message rendering used when none is supplied.

    A model-specific renderer (the base model's own chat template) replaces
    this in real training; the record never stores control tokens.
    """
    return "%s: %s\n" % (role, content)


Formatter = Callable[[str, str], str]


def _message_text(message: Mapping[str, Any]) -> str:
    if message.get("tool_call") is not None:
        return json.dumps({"tool_call": message["tool_call"]}, ensure_ascii=False, sort_keys=True)
    return str(message.get("content") or "")


def _split_trainable(rendered: str, role: str, content: str) -> Optional[Tuple[str, str]]:
    """Split a rendered message into a masked prefix and the trainable body."""
    prefix = "%s: " % role
    if rendered.startswith(prefix) and len(rendered) > len(prefix):
        return prefix, rendered[len(prefix):]
    if content and content in rendered:
        index = rendered.find(content)
        if index > 0:
            return rendered[:index], rendered[index:]
    return None


def _message_segments(
    message: Mapping[str, Any],
    *,
    trainable: bool,
    formatter: Formatter,
    mask_role_prefix: bool = True,
) -> List[Segment]:
    role = str(message.get("role") or "user")
    content = _message_text(message)
    rendered = formatter(role, content)
    if not trainable:
        return [Segment(rendered, False)]
    if mask_role_prefix:
        split = _split_trainable(rendered, role, content)
        if split is not None:
            return [Segment(split[0], False), Segment(split[1], True)]
    return [Segment(rendered, True)]


def segments_for(
    record: Mapping[str, Any],
    *,
    formatter: Optional[Formatter] = None,
) -> List[Segment]:
    """Return the ordered segments of a record with their trainable flags."""
    formatter = formatter or default_format
    kind = record.get("kind")
    segments: List[Segment] = []

    if kind == "completion":
        for message in record.get("context") or []:
            segments.extend(_message_segments(message, trainable=False, formatter=formatter))
        target = str(record.get("target") or "")
        rendered = formatter("assistant", target)
        split = _split_trainable(rendered, "assistant", target)
        if split is not None:
            segments.append(Segment(split[0], False))
            segments.append(Segment(split[1], True))
        else:
            segments.append(Segment(rendered, True))
        return segments

    if kind == "conversation":
        train_on = set(record.get("train_on") or [])
        for turn in record.get("turns") or []:
            segments.extend(
                _message_segments(turn, trainable=turn.get("role") in train_on, formatter=formatter)
            )
        return segments

    if kind == "text":
        return [Segment(str(record.get("text") or ""), True)]

    if kind == "trace":
        tools = record.get("tools")
        if tools:
            segments.append(Segment("tools: %s\n" % json.dumps(tools, ensure_ascii=False, sort_keys=True), False))
        train_on = set(record.get("train_on") or ["assistant"])
        for message in record.get("messages") or []:
            segments.extend(
                _message_segments(message, trainable=message.get("role") in train_on, formatter=formatter)
            )
        return segments

    if kind == "preference":
        raise ValueError(
            "preference record %r trains with recipe='dpo', not SFT rendering" % record.get("id")
        )

    raise ValueError("unknown record kind %r" % (kind,))


def _encode(tokenizer: Any, text: str) -> List[int]:
    if not text:
        return []
    try:
        return list(tokenizer.encode(text, add_special_tokens=False))
    except TypeError:
        return list(tokenizer.encode(text))


def render_record(
    record: Mapping[str, Any],
    tokenizer: Any,
    *,
    formatter: Optional[Formatter] = None,
) -> RenderedSample:
    """Tokenise a record and mask every non-trainable token with -100."""
    input_ids: List[int] = []
    labels: List[int] = []
    for segment in segments_for(record, formatter=formatter):
        ids = _encode(tokenizer, segment.text)
        input_ids.extend(ids)
        labels.extend(ids if segment.trainable else [IGNORE_INDEX] * len(ids))
    return RenderedSample(
        id=str(record.get("id")),
        kind=str(record.get("kind")),
        input_ids=input_ids,
        labels=labels,
    )


def render_dataset(
    records: Iterable[Mapping[str, Any]],
    tokenizer: Any,
    *,
    formatter: Optional[Formatter] = None,
    drop_empty: bool = True,
) -> Iterator[RenderedSample]:
    """Render every trainable record; preference rows are skipped (use DPO)."""
    for record in records:
        if record.get("kind") == "preference":
            continue
        sample = render_record(record, tokenizer, formatter=formatter)
        if drop_empty and sample.trainable_tokens == 0:
            continue
        yield sample


def _chat_apply(tokenizer: Any, messages: List[Dict[str, Any]], *, add_generation_prompt: bool) -> Optional[str]:
    apply = getattr(tokenizer, "apply_chat_template", None)
    if apply is None:
        return None
    try:
        return str(apply(messages, tokenize=False, add_generation_prompt=add_generation_prompt))
    except Exception:
        return None


def _chat_targets(record: Mapping[str, Any]) -> List[List[Dict[str, Any]]]:
    """The message prefixes ending at each trainable assistant turn."""
    kind = record.get("kind")
    mapped: List[Tuple[str, Dict[str, Any]]] = []
    if kind == "completion":
        context = [dict(m) for m in record.get("context") or []]
        target = str(record.get("target") or "")
        return [context + [{"role": "assistant", "content": target}]]
    if kind == "conversation":
        train_on = set(record.get("train_on") or [])
        for turn in record.get("turns") or []:
            role = str(turn.get("role") or "user")
            if role in train_on:
                mapped.append((role, {"role": "assistant", "content": str(turn.get("content") or "")}))
            elif role == "system":
                mapped.append((role, {"role": "system", "content": str(turn.get("content") or "")}))
            else:
                mapped.append((role, {"role": "user", "content": str(turn.get("content") or "")}))
    elif kind == "trace":
        tools = record.get("tools")
        train_on = set(record.get("train_on") or ["assistant"])
        if tools:
            mapped.append(("system", {"role": "system", "content": "tools: " + json.dumps(tools, ensure_ascii=False, sort_keys=True)}))
        for message in record.get("messages") or []:
            if message.get("tool_call") is not None:
                content = json.dumps({"tool_call": message["tool_call"]}, ensure_ascii=False, sort_keys=True)
            else:
                content = str(message.get("content") or "")
            if message.get("role") in train_on:
                mapped.append((str(message.get("role")), {"role": "assistant", "content": content}))
            elif message.get("role") == "system":
                mapped.append(("system", {"role": "system", "content": content}))
            else:
                mapped.append((str(message.get("role") or "user"), {"role": "user", "content": content}))
    samples: List[List[Dict[str, Any]]] = []
    for index, (role, message) in enumerate(mapped):
        if message["role"] == "assistant":
            prefix = [m for _, m in mapped[:index]]
            samples.append(prefix + [message])
    return samples


def render_chat_record(
    record: Mapping[str, Any],
    tokenizer: Any,
    *,
    max_len: Optional[int] = None,
    formatter: Optional[Formatter] = None,
) -> List[RenderedSample]:
    """Template-aware rendering (base model chat template) with exact mask.

    For ``text`` records the whole text is trained on. For chat records each
    trainable assistant turn becomes a sample whose prefix prompt is masked
    using the tokenizer's own ``apply_chat_template``; falls back to the plain
    segment renderer when the tokenizer has no chat template.
    """
    kind = record.get("kind")
    if kind == "preference":
        return []
    if kind == "text":
        ids = _encode(tokenizer, str(record.get("text") or ""))
        if max_len:
            ids = ids[:max_len]
        return [RenderedSample(id=str(record.get("id")), kind=str(kind), input_ids=ids, labels=list(ids))]
    targets = _chat_targets(record)
    if not targets:
        return []
    samples: List[RenderedSample] = []
    for messages in targets:
        if len(messages) < 1 or messages[-1].get("role") != "assistant":
            continue
        prefix_text = _chat_apply(tokenizer, messages[:-1], add_generation_prompt=True)
        full_text = _chat_apply(tokenizer, messages, add_generation_prompt=False)
        if prefix_text is None or full_text is None or not full_text.startswith(prefix_text):
            plain = render_record(record, tokenizer, formatter=formatter)
            ids, labels = plain.input_ids, plain.labels
        else:
            ids_prefix = _encode(tokenizer, prefix_text)
            ids_full = _encode(tokenizer, full_text)
            if ids_full[: len(ids_prefix)] == ids_prefix and len(ids_full) > len(ids_prefix):
                ids = ids_full
                labels = [IGNORE_INDEX] * len(ids_prefix) + ids_full[len(ids_prefix):]
            else:
                plain = render_record(record, tokenizer, formatter=formatter)
                ids, labels = plain.input_ids, plain.labels
        if max_len:
            ids, labels = ids[:max_len], labels[:max_len]
        if any(label != IGNORE_INDEX for label in labels):
            samples.append(RenderedSample(id=str(record.get("id")), kind=str(kind), input_ids=ids, labels=labels))
    return samples


def render_chat_dataset(
    records: Iterable[Mapping[str, Any]],
    tokenizer: Any,
    *,
    max_len: Optional[int] = None,
    formatter: Optional[Formatter] = None,
) -> Iterator[RenderedSample]:
    """Template-aware samples for every trainable record."""
    for record in records:
        for sample in render_chat_record(record, tokenizer, max_len=max_len, formatter=formatter):
            if sample.trainable_tokens > 0:
                yield sample
