"""Builders: turn things you already have into typed training records.

Every builder emits the same record kinds (see ``records.py``), so recipes and
renderers never care where a row came from.

    build_records("evals/support.csv", kind="evals", holdout=0.2)
    build_records("tickets/export.csv", kind="conversations")
    build_records("manuals/", kind="corpus")
"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .records import (
    DataCard,
    Record,
    content_id,
    data_card,
    make_record,
    split_records,
    validate_record,
)

BUILDERS = ("evals", "files", "conversations", "corpus")


@dataclass
class Dataset:
    """Records plus the data card that describes how they were made."""

    records: List[Record]
    card: DataCard
    skipped: List[str] = field(default_factory=list)


# ------------------------------------------------------------------ loading


def _read_rows(path: Path) -> List[Dict[str, Any]]:
    suffix = path.suffix.lower()
    if suffix in (".jsonl", ".ndjson"):
        rows: List[Dict[str, Any]] = []
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    rows.append(json.loads(line))
        return rows
    if suffix == ".json":
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, Mapping):
            for key in ("cases", "rows", "data", "records", "items", "examples"):
                if isinstance(raw.get(key), list):
                    return list(raw[key])
            return [dict(raw)]
        if isinstance(raw, list):
            return list(raw)
        raise ValueError("%s: expected a JSON list or an object holding one" % path)
    if suffix in (".csv", ".tsv"):
        delimiter = "\t" if suffix == ".tsv" else ","
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            return list(csv.DictReader(fh, delimiter=delimiter))
    raise ValueError("%s: unsupported table format (use .csv, .tsv, .json, .jsonl)" % path)


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _maybe_json(value: Any) -> Any:
    if isinstance(value, str):
        stripped = value.strip()
        if stripped[:1] in "[{":
            try:
                return json.loads(stripped)
            except json.JSONDecodeError:
                return value
    return value


def _source(path: Any, row: int, **extra: Any) -> Dict[str, Any]:
    src: Dict[str, Any] = {"path": str(path), "row": row}
    src.update({k: v for k, v in extra.items() if v is not None})
    return src


# ------------------------------------------------------------------ builders


def _evals_records(source: Any, *, system: Optional[str] = None, path: Optional[Path] = None) -> Tuple[List[Record], List[str]]:
    skipped: List[str] = []
    cases: List[Mapping[str, Any]]
    if isinstance(source, (str, Path)):
        try:  # use CircuitFlow's own case loader when it is installed
            from circuitflow.evalkit import load_cases  # type: ignore

            cases = [c for c in load_cases(str(source))]
            cases = [
                {"input": getattr(c, "input", None), "expected": getattr(c, "expected", None),
                 "name": getattr(c, "name", None), "tags": getattr(c, "tags", None)} if not isinstance(c, Mapping) else c
                for c in cases
            ]
        except Exception:
            cases = _read_rows(Path(source))
    elif isinstance(source, Mapping):
        cases = [source]
    else:
        cases = list(source)

    judged_only = 0
    records: List[Record] = []
    for index, case in enumerate(cases):
        if not isinstance(case, Mapping):
            skipped.append("row %d: not an object" % (index + 1))
            continue
        case_input = case.get("input", case.get("question", case.get("prompt")))
        expected = case.get("expected", case.get("answer", case.get("output")))
        if expected is None or (isinstance(expected, str) and not expected.strip()):
            expected = None
        if case_input is None or (isinstance(case_input, str) and not case_input.strip()) or expected is None:
            judged_only += 1
            continue
        tags = case.get("tags")
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]
        context: List[Dict[str, str]] = []
        if system:
            context.append({"role": "system", "content": str(system)})
        context.append({"role": "user", "content": _as_text(case_input)})
        record = make_record(
            "completion",
            id=content_id({"kind": "completion", "context": context, "target": _as_text(expected)}),
            source=_source(path if path is not None else "input", index + 1),
            context=context,
            target=_as_text(expected),
        )
        if tags:
            record["tags"] = list(tags)
        if isinstance(case.get("metadata"), Mapping):
            record["metadata"] = dict(case["metadata"])  # type: ignore[arg-type]
        if case.get("name"):
            record["group"] = "case:" + str(case["name"])
        records.append(record)
    if judged_only:
        skipped.append("%d judged-only case(s) need a reference or rejection sampling" % judged_only)
    return records, skipped


def _files_records(
    rows: Sequence[Mapping[str, Any]],
    *,
    path: Optional[Path] = None,
    prompt: Optional[str] = None,
    response: Optional[str] = None,
    system: Optional[str] = None,
    columns: Sequence[str] = ("prompt", "response", "input", "output", "question", "answer", "instruction", "completion"),
) -> Tuple[List[Record], List[str]]:
    skipped: List[str] = []
    records: List[Record] = []
    prompt_col, response_col = prompt, response
    if not prompt_col or not response_col:
        keys = set()
        for row in rows[:20]:
            keys.update(row.keys())
        found = [c for c in columns if c in keys]
        if not prompt_col and found:
            prompt_col = found[0]
        if not response_col and len(found) > 1:
            response_col = found[1]
    if not prompt_col or not response_col:
        raise ValueError(
            "files builder needs --prompt-col/--response-col or detectable prompt/response columns (found %s)"
            % sorted(rows[0].keys() if rows else [])
        )
    for index, row in enumerate(rows):
        p, r = row.get(prompt_col), row.get(response_col)
        if p is None or r is None or str(p) == "" or str(r) == "":
            skipped.append("row %d: empty prompt or response" % (index + 1))
            continue
        context: List[Dict[str, str]] = []
        if system:
            context.append({"role": "system", "content": str(system)})
        context.append({"role": "user", "content": _as_text(p)})
        records.append(
            make_record(
                "completion",
                source=_source(path if path is not None else "input", index + 1),
                context=context,
                target=_as_text(r),
            )
        )
    return records, skipped


def _conversation_record(
    turns: Sequence[Mapping[str, Any]], *, train_on: Sequence[str], source: Mapping[str, Any], thread: Optional[str] = None
) -> Optional[Record]:
    clean: List[Dict[str, Any]] = []
    for turn in turns:
        if not isinstance(turn, Mapping):
            continue
        role = turn.get("role")
        content = turn.get("content")
        if not role or content is None:
            continue
        clean.append({"role": str(role), "content": _as_text(content)})
    if not clean or not any(t["role"] in train_on for t in clean):
        return None
    record = make_record(
        "conversation",
        source=dict(source),
        turns=clean,
        train_on=list(train_on),
    )
    if thread:
        record["thread_id"] = str(thread)
        record["group"] = "thread:" + str(thread)
    return record


def _parse_turns(value: Any) -> Optional[List[Mapping[str, Any]]]:
    value = _maybe_json(value)
    if isinstance(value, list):
        return [v for v in value if isinstance(v, Mapping)]
    return None


def _conversations_records(
    source: Any,
    *,
    train_on: Sequence[str] = ("agent", "assistant"),
    path: Optional[Path] = None,
    thread_col: str = "thread_id",
    role_col: str = "role",
    content_col: str = "content",
) -> Tuple[List[Record], List[str]]:
    skipped: List[str] = []
    records: List[Record] = []
    rows: List[Any]
    if isinstance(source, (str, Path)):
        rows = _read_rows(Path(source))
    elif isinstance(source, Mapping):
        rows = [source]
    else:
        rows = list(source)

    # Whole-thread rows: {"turns": [...]} / {"messages": [...]}
    thread_rows = [r for r in rows if isinstance(r, Mapping) and (_parse_turns(r.get("turns") or r.get("messages")) is not None)]
    if thread_rows and len(thread_rows) == len(rows):
        for index, row in enumerate(thread_rows):
            turns = _parse_turns(row.get("turns") or row.get("messages")) or []
            thread = row.get(thread_col) or row.get("id") or ("thread-%d" % (index + 1))
            record = _conversation_record(
                turns,
                train_on=train_on,
                source=_source(path if path is not None else "input", index + 1, thread=thread),
                thread=str(thread),
            )
            if record is None:
                skipped.append("row %d: no trainable turns" % (index + 1))
            else:
                records.append(record)
        return records, skipped

    # Long format: one row per turn with thread_id / role / content.
    threads: Dict[str, List[Tuple[float, Dict[str, Any]]]] = {}
    for index, row in enumerate(rows):
        if not isinstance(row, Mapping):
            skipped.append("row %d: not an object" % (index + 1))
            continue
        thread = row.get(thread_col) or row.get("thread") or row.get("conversation_id") or "thread-1"
        # A whole thread packed into one cell: turns/messages/transcript
        packed = _parse_turns(row.get("turns") or row.get("messages") or row.get("transcript"))
        if packed is not None:
            alt_thread = row.get(thread_col) or row.get("id") or ("thread-%d" % (index + 1))
            record = _conversation_record(
                packed, train_on=train_on,
                source=_source(path if path is not None else "input", index + 1, thread=alt_thread),
                thread=str(alt_thread),
            )
            if record is None:
                skipped.append("row %d: no trainable turns" % (index + 1))
            else:
                records.append(record)
            continue
        role = row.get(role_col) or row.get("speaker") or row.get("from")
        content = row.get(content_col) or row.get("text") or row.get("message")
        if not role or content is None:
            skipped.append("row %d: missing role/content" % (index + 1))
            continue
        order = row.get("order") or row.get("index") or row.get("turn") or index
        try:
            order_key = float(order)
        except (TypeError, ValueError):
            order_key = float(index)
        threads.setdefault(str(thread), []).append((order_key, {"role": str(role), "content": content}))

    for thread, packed_turns in threads.items():
        packed_turns.sort(key=lambda pair: pair[0])
        turns = [t for _, t in packed_turns]
        record = _conversation_record(
            turns,
            train_on=train_on,
            source=_source(path if path is not None else "input", 0, thread=thread),
            thread=thread,
        )
        if record is None:
            skipped.append("thread %s: no trainable turns" % thread)
        else:
            records.append(record)
    return records, skipped


_CORPUS_SUFFIXES = {".md", ".markdown", ".txt", ".text", ".rst"}
_PDF_SUFFIXES = {".pdf"}
_DOCX_SUFFIXES = {".docx"}


def _read_document(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in _CORPUS_SUFFIXES:
        return path.read_text(encoding="utf-8", errors="replace")
    if suffix in _PDF_SUFFIXES:
        try:
            import pypdf  # type: ignore
        except ImportError as exc:
            try:
                from .installer import ensure_package

                ensure_package("pypdf", "pypdf")
                import pypdf  # type: ignore
            except Exception as inner:
                raise ImportError("reading PDFs needs pypdf: pip install pypdf") from inner
        reader = pypdf.PdfReader(str(path))
        return "\n\n".join((page.extract_text() or "") for page in reader.pages)
    if suffix in _DOCX_SUFFIXES:
        try:
            import docx  # type: ignore
        except ImportError as exc:
            try:
                from .installer import ensure_package

                ensure_package("docx", "python-docx")
                import docx  # type: ignore
            except Exception as inner:
                raise ImportError("reading DOCX needs python-docx: pip install python-docx") from inner
        document = docx.Document(str(path))
        return "\n\n".join(p.text for p in document.paragraphs if p.text.strip())
    raise ValueError("%s: unsupported corpus format" % path)


def chunk_text(text: str, *, max_chars: int = 1500) -> List[str]:
    """Split a document into chunks on paragraph/sentence/whitespace boundaries."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    if not paragraphs:
        cleaned = text.strip()
        paragraphs = [cleaned] if cleaned else []
    chunks: List[str] = []
    current = ""
    for paragraph in paragraphs:
        candidate = (current + "\n\n" + paragraph).strip() if current else paragraph
        if len(candidate) <= max_chars:
            current = candidate
            continue
        if current:
            chunks.append(current)
            current = ""
        while len(paragraph) > max_chars:
            cut = paragraph.rfind(" ", 0, max_chars)
            if cut < max_chars // 2:
                cut = paragraph.rfind("\n", 0, max_chars)
            if cut < max_chars // 2:
                cut = max_chars
            piece = paragraph[:cut].strip()
            if piece:
                chunks.append(piece)
            paragraph = paragraph[cut:].strip()
        current = paragraph
    if current:
        chunks.append(current)
    return chunks


def _corpus_records(
    source: Any, *, max_chars: int = 1500, path: Optional[Path] = None
) -> Tuple[List[Record], List[str]]:
    skipped: List[str] = []
    records: List[Record] = []
    candidate_paths: List[Path] = []
    if isinstance(source, (str, Path)):
        base = Path(source)
        if base.is_dir():
            candidate_paths = sorted(p for p in base.rglob("*") if p.is_file() and not p.name.startswith("."))
        elif base.is_file():
            candidate_paths = [base]
        else:
            raise FileNotFoundError(str(base))
    else:
        candidate_paths = [Path(p) for p in source]

    for doc_path in candidate_paths:
        suffix = doc_path.suffix.lower()
        if suffix not in _CORPUS_SUFFIXES | _PDF_SUFFIXES | _DOCX_SUFFIXES:
            skipped.append("%s: unsupported format" % doc_path.name)
            continue
        try:
            text = _read_document(doc_path)
        except (ValueError, ImportError) as exc:
            skipped.append("%s: %s" % (doc_path.name, exc))
            continue
        if not text.strip():
            skipped.append("%s: empty" % doc_path.name)
            continue
        doc_id = doc_path.name if path is None else (
            str(doc_path.relative_to(path)) if path.is_dir() and doc_path.is_relative_to(path) else doc_path.name
        )
        for chunk_no, chunk in enumerate(chunk_text(text, max_chars=max_chars), 1):
            record = make_record(
                "text",
                source=_source(doc_path, chunk_no),
                doc_id=doc_id,
                text=chunk,
            )
            record["group"] = "doc:" + doc_id
            records.append(record)
    return records, skipped


# ------------------------------------------------------------------ public


def build_records(
    source: Any,
    kind: Optional[str] = None,
    *,
    holdout: float = 0.2,
    val: float = 0.0,
    seed: int = 0,
    **options: Any,
) -> List[Record]:
    """Build split training records from a source.

    ``kind`` is one of ``evals``, ``files``, ``conversations``, ``corpus``.
    A directory source defaults to ``corpus``; everything else needs an
    explicit kind because the same CSV could be any of them.
    """
    return build_dataset(source, kind, holdout=holdout, val=val, seed=seed, **options).records


def build_dataset(
    source: Any,
    kind: Optional[str] = None,
    *,
    holdout: float = 0.2,
    val: float = 0.0,
    seed: int = 0,
    name: Optional[str] = None,
    eval_inputs: Optional[Iterable[Any]] = None,
    **options: Any,
) -> Dataset:
    """Build records, split them by group, and describe them with a data card."""
    path: Optional[Path] = None
    if isinstance(source, (str, Path)) and Path(source).exists():
        path = Path(source)
        if Path(source).is_dir() and kind is None:
            kind = "corpus"
    if kind is None:
        raise ValueError("build_records needs kind= one of %s" % ", ".join(BUILDERS))
    if kind in ("evals", "eval"):
        records, skipped = _evals_records(source, system=options.get("system"), path=path)
    elif kind in ("files", "completions"):
        rows = _read_rows(path) if path is not None else list(source)
        records, skipped = _files_records(
            rows, path=path, prompt=options.get("prompt"), response=options.get("response"), system=options.get("system")
        )
    elif kind in ("conversations", "conversation"):
        train_on = options.get("train_on") or ("agent", "assistant")
        records, skipped = _conversations_records(source, train_on=train_on, path=path)
    elif kind == "corpus":
        records, skipped = _corpus_records(source, max_chars=int(options.get("max_chars", 1500)), path=path)
    else:
        raise ValueError("unknown builder %r (expected one of %s)" % (kind, ", ".join(BUILDERS)))

    split = split_records(records, holdout=holdout, val=val, seed=seed)
    label = name or (path.name if path is not None else kind)
    card = data_card(split, name=label, skipped=skipped, eval_inputs=eval_inputs)
    return Dataset(records=split, card=card, skipped=skipped)
