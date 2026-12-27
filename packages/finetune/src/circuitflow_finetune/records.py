"""Typed training records: the canonical shape, splits and the data card.

A record is a plain dict — easy to write as JSONL, easy to inspect, no
framework types. See ``docs/training-data.md`` for the five kinds.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple

KINDS = ("completion", "conversation", "text", "trace", "preference")
SPLITS = ("train", "val", "holdout")

#: Alias kept for type readers; a record is a plain JSON-able dict.
Record = Dict[str, Any]


def _require(record: Mapping[str, Any], field_name: str) -> Any:
    value = record.get(field_name)
    if value is None:
        raise ValueError("%s record %r is missing %r" % (record.get("kind"), record.get("id"), field_name))
    return value


def _validate_messages(messages: Any, where: str) -> None:
    if not isinstance(messages, list):
        raise ValueError("%s must be a list of message dicts" % where)
    for message in messages:
        if not isinstance(message, dict) or not isinstance(message.get("role"), str):
            raise ValueError("%s entries need a string 'role'" % where)


def validate_record(record: Mapping[str, Any]) -> Record:
    """Check a record's envelope and kind-specific fields. Returns it as a dict."""
    if not isinstance(record, Mapping):
        raise ValueError("a record must be a mapping, got %s" % type(record).__name__)
    out = dict(record)
    kind = out.get("kind")
    if kind not in KINDS:
        raise ValueError("unknown record kind %r (expected one of %s)" % (kind, ", ".join(KINDS)))
    if "id" not in out or not str(out["id"]):
        raise ValueError("%s record needs an 'id'" % kind)
    if out.get("split") not in SPLITS:
        out["split"] = "train"
    if "source" in out and not isinstance(out["source"], Mapping):
        raise ValueError("record 'source' must be a mapping")

    if kind == "completion":
        _validate_messages(_require(out, "context"), "completion.context")
        if not isinstance(out.get("target"), str):
            raise ValueError("completion record %r needs a string 'target'" % out["id"])
    elif kind == "conversation":
        turns = _require(out, "turns")
        _validate_messages(turns, "conversation.turns")
        train_on = out.get("train_on")
        if not isinstance(train_on, list) or not train_on:
            raise ValueError("conversation record %r needs a non-empty 'train_on' role list" % out["id"])
        if not any(t.get("role") in train_on for t in turns):
            raise ValueError("conversation record %r has no turns matching train_on" % out["id"])
    elif kind == "text":
        if not isinstance(out.get("text"), str) or not out["text"].strip():
            raise ValueError("text record %r needs non-empty 'text'" % out["id"])
        if not str(out.get("doc_id") or ""):
            raise ValueError("text record %r needs a 'doc_id'" % out["id"])
    elif kind == "trace":
        _validate_messages(_require(out, "messages"), "trace.messages")
        train_on = out.get("train_on") or ["assistant"]
        out["train_on"] = list(train_on)
        if "tools" in out and not isinstance(out["tools"], list):
            raise ValueError("trace 'tools' must be a list")
        if not any(m.get("role") in out["train_on"] for m in out["messages"]):
            raise ValueError("trace record %r has no turns matching train_on" % out["id"])
    elif kind == "preference":
        _validate_messages(_require(out, "context"), "preference.context")
        for key in ("chosen", "rejected"):
            if not isinstance(out.get(key), str):
                raise ValueError("preference record %r needs a string %r" % (out["id"], key))
    return out


def make_record(
    kind: str,
    *,
    id: Optional[str] = None,
    split: str = "train",
    source: Optional[Mapping[str, Any]] = None,
    **fields: Any,
) -> Record:
    """Build and validate a record. A missing id is derived from the content."""
    record: Record = {"id": id, "kind": kind, "split": split}
    if source is not None:
        record["source"] = dict(source)
    record.update(fields)
    if not record.get("id"):
        record["id"] = content_id(record)
    return validate_record(record)


def content_id(record: Mapping[str, Any]) -> str:
    """Stable short id derived from the record's trainable content, sans envelope."""
    payload = {k: v for k, v in record.items() if k not in ("id", "split", "source")}
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------- JSONL I/O


def write_jsonl(records: Iterable[Mapping[str, Any]], path: Any) -> int:
    """Write validated records as JSONL (one object per line). Returns the count."""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with out_path.open("w", encoding="utf-8") as fh:
        for record in records:
            valid = validate_record(record)
            fh.write(json.dumps(valid, ensure_ascii=False) + "\n")
            count += 1
    return count


def read_jsonl(path: Any) -> List[Record]:
    """Read a JSONL file of records, validating each one."""
    records: List[Record] = []
    with Path(path).open("r", encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError("%s:%d is not valid JSON: %s" % (path, line_no, exc)) from exc
            records.append(validate_record(raw))
    return records


# -------------------------------------------------------------------- splits


def _group_key(record: Mapping[str, Any]) -> str:
    """The unit that must not straddle splits: document / thread, else the record."""
    if record.get("group"):
        return str(record["group"])
    if record["kind"] == "text":
        return "doc:" + str(record.get("doc_id") or record["id"])
    if record["kind"] == "conversation":
        thread = record.get("thread_id") or (record.get("source") or {}).get("thread")
        if thread:
            return "thread:" + str(thread)
    return "row:" + str(record["id"])


def _hash_rank(key: str, seed: int) -> str:
    return hashlib.sha1(("%s:%s" % (seed, key)).encode("utf-8")).hexdigest()


def split_records(
    records: Sequence[Mapping[str, Any]],
    *,
    holdout: float = 0.2,
    val: float = 0.0,
    seed: int = 0,
    group_by: Optional[Callable[[Mapping[str, Any]], str]] = None,
) -> List[Record]:
    """Assign train/val/holdout splits by group (document, thread or row).

    Groups are ranked by a seeded hash so the same data splits the same way.
    Whole groups move together, so a thread or chapter never appears on both
    sides. Small inputs keep at least one holdout group when one exists, and at
    least one train group whenever there are two or more groups.
    """
    if not (0.0 <= holdout < 1.0) or not (0.0 <= val < 1.0) or holdout + val >= 1.0:
        raise ValueError("holdout and val must each be in [0, 1) and sum to less than 1")
    if not records:
        return []

    grouper = group_by or _group_key
    groups: Dict[str, List[int]] = {}
    for index, record in enumerate(records):
        groups.setdefault(str(grouper(record)), []).append(index)

    keys = sorted(groups, key=lambda key: _hash_rank(key, seed))
    total = len(keys)
    n_hold = int(math.floor(total * holdout + 0.5)) if holdout > 0 else 0
    n_val = int(math.floor(total * val + 0.5)) if val > 0 else 0
    if total <= 1:
        n_hold = n_val = 0
    else:
        if holdout > 0:
            n_hold = min(max(1, n_hold), total - 1)
        if val > 0:
            room = total - 1 - n_hold if holdout > 0 else total - 1
            n_val = min(max(1, n_val), max(0, room))

    split_for_key: Dict[str, str] = {}
    for position, key in enumerate(keys):
        if position < n_hold:
            split_for_key[key] = "holdout"
        elif position < n_hold + n_val:
            split_for_key[key] = "val"
        else:
            split_for_key[key] = "train"

    out: List[Record] = []
    for index, record in enumerate(records):
        item = dict(record)
        item["split"] = split_for_key[str(grouper(record))]
        out.append(item)
    return out


def contamination(
    records: Iterable[Mapping[str, Any]],
    eval_inputs: Iterable[Any],
    *,
    normalize: bool = True,
) -> List[str]:
    """Return record ids whose input also appears in the eval inputs.

    Compares training/completion context, conversation first turn and text
    records against the eval cases by their input.
    """
    def norm(value: Any) -> str:
        text = value if isinstance(value, str) else json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
        return re.sub(r"\s+", " ", text).strip().lower() if normalize else text

    wanted = {norm(value) for value in eval_inputs}
    hits: List[str] = []
    for record in records:
        candidates: List[Any] = []
        if record.get("kind") == "completion":
            context = record.get("context") or []
            if context:
                candidates.append(context[-1].get("content", ""))
        elif record.get("kind") == "conversation":
            turns = record.get("turns") or []
            if turns:
                candidates.append(turns[0].get("content", ""))
        elif record.get("kind") == "text":
            candidates.append(record.get("text", ""))
        if any(norm(candidate) in wanted for candidate in candidates if isinstance(candidate, str)):
            hits.append(str(record.get("id")))
    return hits


# ----------------------------------------------------------------- data card


@dataclass
class SplitStats:
    """Row counts per split."""

    train: int = 0
    val: int = 0
    holdout: int = 0

    def as_dict(self) -> Dict[str, int]:
        return {"train": self.train, "val": self.val, "holdout": self.holdout}


@dataclass
class DataCard:
    """A summary of a built dataset — the thing you read before training."""

    name: str
    total: int
    kinds: Dict[str, int] = field(default_factory=dict)
    splits: SplitStats = field(default_factory=SplitStats)
    sources: List[str] = field(default_factory=list)
    flagged: List[str] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)
    est_target_tokens: int = 0
    contamination: List[str] = field(default_factory=list)
    samples: Dict[str, Any] = field(default_factory=dict)

    def lines(self) -> List[str]:
        out = ["%s · %s records · ~%s target tokens" % (self.name, self.total, f"{self.est_target_tokens:,}")]
        if self.kinds:
            out.append("  kinds:      " + "  ".join("%s %d" % (k, self.kinds[k]) for k in KINDS if self.kinds.get(k)))
        out.append(
            "  splits:     train %d  val %d  holdout %d" % (self.splits.train, self.splits.val, self.splits.holdout)
        )
        if self.sources:
            out.append("  sources:    " + " · ".join(self.sources))
        out.append("  checks:     contamination %d" % len(self.contamination))
        if self.flagged:
            out.append("  flags:      " + " · ".join(self.flagged))
        if self.skipped:
            out.append("  skipped:    " + " · ".join(self.skipped))
        return out

    def __str__(self) -> str:
        return "\n".join(self.lines())


def _target_text(record: Mapping[str, Any]) -> str:
    """The part of a record the model is trained to produce."""
    kind = record["kind"]
    if kind == "completion":
        return str(record.get("target") or "")
    if kind == "conversation":
        train_on = set(record.get("train_on") or [])
        return "\n".join(str(t.get("content") or "") for t in record.get("turns") or [] if t.get("role") in train_on)
    if kind == "text":
        return str(record.get("text") or "")
    if kind == "trace":
        train_on = set(record.get("train_on") or ["assistant"])
        return "\n".join(
            json.dumps(m, ensure_ascii=False) for m in record.get("messages") or [] if m.get("role") in train_on
        )
    if kind == "preference":
        return str(record.get("chosen") or "")
    return ""


def data_card(
    records: Sequence[Mapping[str, Any]],
    *,
    name: str = "dataset",
    flags: Optional[Sequence[str]] = None,
    skipped: Optional[Sequence[str]] = None,
    eval_inputs: Optional[Iterable[Any]] = None,
    samples: Optional[Mapping[str, Any]] = None,
) -> DataCard:
    """Summarise records: counts, splits, sources, estimated tokens, overlaps."""
    kinds: Dict[str, int] = {}
    splits = SplitStats()
    sources: Dict[str, int] = {}
    tokens = 0
    for record in records:
        kind = record.get("kind")
        kinds[kind] = kinds.get(kind, 0) + 1
        split = record.get("split") or "train"
        if split == "holdout":
            splits.holdout += 1
        elif split == "val":
            splits.val += 1
        else:
            splits.train += 1
        source = record.get("source") or {}
        path = source.get("path") if isinstance(source, Mapping) else None
        if path:
            sources[str(path)] = sources.get(str(path), 0) + 1
        text = _target_text(record)
        tokens += max(1, int(math.ceil(len(text) / 4.0))) if text else 0
    contamination_hits = contamination(records, eval_inputs) if eval_inputs is not None else []
    return DataCard(
        name=name,
        total=len(records),
        kinds=kinds,
        splits=splits,
        sources=["%s (%d)" % (path, count) for path, count in sources.items()],
        flagged=list(flags or []),
        skipped=list(skipped or []),
        est_target_tokens=tokens,
        contamination=contamination_hits,
        samples=dict(samples or {}),
    )
