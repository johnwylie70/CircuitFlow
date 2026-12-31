"""Search for open models: built-in catalog and Hugging Face Hub.

Wildcards use shell-style patterns (``qwen3*``, ``*llama*8b*``); without a
wildcard a case-insensitive substring match is used.
"""

from __future__ import annotations

import fnmatch
from typing import Any, Callable, Dict, List, Optional

from .catalog import CATALOG
from .download import _hf


class SearchError(RuntimeError):
    """A model search failed."""


def _matches(candidate: str, query: str, wildcard: bool) -> bool:
    text = candidate.lower()
    names = [text, text.rsplit("/", 1)[-1]]
    return any(fnmatch.fnmatchcase(n, query) if wildcard else query in n for n in names)


def search_models(
    query: str,
    *,
    source: str = "auto",
    limit: int = 10,
    auto_install: Optional[bool] = None,
    log: Optional[Callable[[str], None]] = None,
) -> List[Dict[str, Any]]:
    """Find models by id pattern in the local catalog and/or Hugging Face Hub.

    ``source`` is ``auto`` (catalog matches first, then Hub), ``catalog`` or
    ``huggingface``. Returns dicts with at least ``id`` and ``source``; Hub
    results include downloads/likes/gated when reported.
    """
    text = str(query or "").strip().lower()
    if not text:
        raise ValueError("search query cannot be empty")
    if source not in ("auto", "catalog", "huggingface", "hf"):
        raise ValueError("source must be auto, catalog or huggingface")
    wildcard = any(ch in text for ch in "*?[")
    out: List[Dict[str, Any]] = []
    seen = set()

    if source in ("auto", "catalog"):
        for model in CATALOG:
            haystacks = [model.id, model.notes, model.licence]
            if any(_matches(value, text, wildcard) for value in haystacks):
                if model.id not in seen:
                    seen.add(model.id)
                    out.append({
                        "id": model.id,
                        "source": "catalog",
                        "params_b": model.params_b,
                        "context": model.context,
                        "licence": model.licence,
                        "notes": model.notes,
                    })

    want_hub = source in ("auto", "huggingface", "hf")
    if want_hub and (source != "auto" or len(out) < limit):
        try:
            hf = _hf(auto_install, log or (lambda m: None))
            api = hf.HfApi()
            stem = text
            for marker in ("*", "?", "["):
                if marker in stem:
                    stem = stem.split(marker, 1)[0]
                    break
            kwargs: Dict[str, Any] = {"limit": max(limit * 3, 25)}
            if stem:
                kwargs["search"] = stem
            try:
                models = list(api.list_models(sort="downloads", direction=-1, **kwargs))
            except TypeError:
                models = list(api.list_models(search=stem, limit=kwargs["limit"]) if stem else api.list_models(limit=kwargs["limit"]))
            for info in models:
                model_id = str(getattr(info, "modelId", None) or getattr(info, "id", None) or "")
                if not model_id or not _matches(model_id, text, wildcard):
                    continue
                if model_id in seen:
                    continue
                seen.add(model_id)
                out.append({
                    "id": model_id,
                    "source": "huggingface",
                    "downloads": getattr(info, "downloads", None),
                    "likes": getattr(info, "likes", None),
                    "gated": getattr(info, "gated", None),
                })
        except Exception as exc:  # noqa: BLE001
            if source == "auto" and out:
                pass  # catalog matches are still useful if the Hub is unreachable
            else:
                raise SearchError("Hugging Face search failed: %s" % exc) from exc

    return out[: max(1, int(limit))]
