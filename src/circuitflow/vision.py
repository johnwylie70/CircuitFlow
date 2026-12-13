"""The vision node's local ops — OCR and remove-background.

`pip install circuitflow[vision]` (pytesseract + rembg; pytesseract also
needs the `tesseract` binary on PATH, rembg downloads its model on
first use). Both fail with a named error naming the extra when the
backend is absent — the canvas's other vision ops (QA, extract,
enhance) are model calls and belong to @agent, not here.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any, Dict, Union

from .debuglog import get_logger
from .imgops import _result, _to_image
from .models.base import CircuitFlowError

_log = get_logger("vision")

ImageLike = Union[str, Path, bytes, bytearray, Any]


def ocr(image: ImageLike, lang: str = "eng") -> Dict[str, Any]:
    """Read text from an image: {"text", "value"} (the canvas OCR shape)."""
    try:
        import pytesseract
    except ImportError:
        raise CircuitFlowError(
            "OCR needs pytesseract and the tesseract binary — "
            "pip install circuitflow[vision]")
    text = pytesseract.image_to_string(_to_image(image), lang=lang)
    return {"text": text, "value": text}


def remove_background(image: ImageLike) -> Dict[str, Any]:
    """Cut the subject out; returns the canvas modify shape (PNG bytes)."""
    try:
        from rembg import remove
    except ImportError:
        raise CircuitFlowError(
            "remove-background needs rembg — pip install circuitflow[vision]")
    source = _to_image(image)
    buffer = io.BytesIO()
    source.save(buffer, format="PNG")
    cut = remove(buffer.getvalue())
    from PIL import Image
    return _result(Image.open(io.BytesIO(cut)).convert("RGBA"))


__all__ = ["ocr", "remove_background"]
