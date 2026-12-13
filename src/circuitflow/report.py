"""The report node — AI-generate a document from accumulated data.

`pip install circuitflow` is enough (the model registry is core). One
model call: a system prompt shaped by `template`, the data as JSON,
and the artefact back in the canvas report shape —
``{"value": text, "name": "report.md", "outputExt": ..., "outputMimeType": ...}``
— which `save.files` writes under that name.

    doc = report(rows, model="fast", template="executive-summary")
    save.files("reports", doc)

`model` is a binding name resolved through the model registry (the
same `CONFIG["models"]` @agent uses; pass `config=` to resolve against
a specific CONFIG), or a model object with a `complete()` method.
`template` is one of the canvas names — ``auto``, ``executive-summary``,
``data-analysis``, ``comparison`` — or any other string, which is then
used verbatim as the custom instruction. `format` is ``markdown``
(default) or ``html`` and only steers the instruction + the reported
extension/mime type; rendering HTML to PDF stays `pdf.render`'s job.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Mapping, Optional, Union

from .debuglog import get_logger
from .models.base import Model
from .models.registry import make as _make_model

_log = get_logger("report")

_TEMPLATES: Dict[str, str] = {
    "auto": (
        "Write a clear, well-structured report from the data provided. "
        "Lead with what matters most; keep every claim tied to the data."
    ),
    "executive-summary": (
        "Write an executive summary for decision-makers: the situation, "
        "the key numbers, the risks, and the recommended actions. "
        "Short paragraphs, no padding."
    ),
    "data-analysis": (
        "Analyse the data: describe the notable patterns, trends and "
        "outliers with the actual numbers, then state what they imply. "
        "Show your workings in prose; invent nothing."
    ),
    "comparison": (
        "Compare the items in the data side by side: dimensions, "
        "strengths and weaknesses per item, then a verdict."
    ),
}

_FORMATS = {
    "markdown": ("md", "text/markdown", "Reply with Markdown only."),
    "html": ("html", "text/html",
             "Reply with a single complete HTML document only, no markdown fences."),
}

_DATA_CHAR_CAP = 100_000


def _resolve(model: Any, config: Optional[Mapping[str, Any]]) -> Model:
    if hasattr(model, "complete"):
        return model  # type: ignore[return-value]
    return _make_model(str(model), config)


def report(data: Any, *, model: Any = "default", template: str = "auto",
           format: str = "markdown",
           config: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Generate a report document from `data`; return the canvas shape."""
    fmt = format.lower()
    if fmt not in _FORMATS:
        raise ValueError("format must be 'markdown' or 'html', got %r" % format)
    ext, mime, fmt_instruction = _FORMATS[fmt]
    instruction = _TEMPLATES.get(template, str(template))
    payload = json.dumps(data, default=str)
    if len(payload) > _DATA_CHAR_CAP:
        payload = payload[:_DATA_CHAR_CAP] + "\n…(data truncated)"
    provider = _resolve(model, config)
    reply = provider.complete([
        {"role": "system",
         "content": "%s %s" % (instruction, fmt_instruction)},
        {"role": "user", "content": payload},
    ])
    text = str(getattr(reply, "text", "") or "")
    _log.debug("report: %d chars via %s", len(text), getattr(provider, "name", model))
    return {
        "value": text,
        "name": "report.%s" % ext,
        "outputExt": ext,
        "outputMimeType": mime,
    }


__all__ = ["report"]
