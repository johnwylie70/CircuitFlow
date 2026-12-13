"""The vision node's local ops — OCR and remove-background.

Backend ladder, easiest first (all lazy, behind `circuitflow[vision]`):

- OCR: **RapidOCR** (`rapidocr` + `onnxruntime` — pure pip, models
  bundled in the wheel, no system binary; the default small models are
  English/Chinese). Falls back to pytesseract when it happens to be
  installed (it needs the `tesseract` system binary, which is exactly
  the friction RapidOCR removes). Note: onnxruntime has no Python 3.15
  wheel yet, so on 3.15 the named error below is the behaviour until
  upstream ships one.
- Remove-background: **snipbg** (onnxruntime + Pillow only; the u2net
  model downloads once to its cache dir). Falls back to rembg when
  installed; transparent-background/withoutbg were evaluated and
  rejected (PyTorch drag-in / 1.5GB bundle).

Both fail with a named error naming the extra when no backend is
usable. The canvas's other vision ops (QA, extract, enhance) are model
calls and belong to @agent, not here.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from .debuglog import get_logger
from .imgops import _result, _to_image
from .models.base import CircuitFlowError

_log = get_logger("vision")

ImageLike = Union[str, Path, bytes, bytearray, Any]

_engine: Any = None


def _rapid_engine() -> Any:
    global _engine
    if _engine is None:
        from rapidocr import RapidOCR
        _engine = RapidOCR()
    return _engine


def _ocr_rapid(image: Any) -> Optional[Dict[str, Any]]:
    try:
        engine = _rapid_engine()
    except Exception as exc:  # rapidocr missing, or onnxruntime wheel absent
        _log.debug("rapidocr unavailable: %s", exc)
        return None
    result = engine(image)
    txts = list(getattr(result, "txts", None) or ())
    if not txts and isinstance(result, (list, tuple)):  # older rapidocr tuple shape
        return None
    scores = list(getattr(result, "scores", None) or ())
    boxes = getattr(result, "boxes", None)
    lines: List[Dict[str, Any]] = []
    for i, text in enumerate(txts):
        box = None
        if boxes is not None and i < len(boxes):
            try:
                box = [[float(x), float(y)] for x, y in boxes[i]]
            except Exception:
                box = None
        lines.append({
            "text": str(text),
            "score": float(scores[i]) if i < len(scores) else None,
            "box": box,
        })
    text = "\n".join(line["text"] for line in lines)
    return {"text": text, "value": text, "lines": lines}


def _ocr_tesseract(image: Any, lang: str) -> Optional[Dict[str, Any]]:
    try:
        import pytesseract
    except ImportError:
        return None
    text = pytesseract.image_to_string(image, lang=lang)
    return {"text": text, "value": text,
            "lines": [{"text": text, "score": None, "box": None}] if text else []}


def ocr(image: ImageLike, lang: str = "eng") -> Dict[str, Any]:
    """Read text from an image.

    Returns ``{"text", "value", "lines": [{"text", "score", "box"}]}`` —
    the canvas OCR shape plus per-line confidence/boxes when the backend
    provides them. `lang` is a pytesseract-era knob: RapidOCR's bundled
    models are multilingual and selected at engine build, so it is
    accepted and logged, not honoured per call.
    """
    pil = _to_image(image)
    out = _ocr_rapid(pil) or _ocr_tesseract(pil, lang)
    if out is None:
        raise CircuitFlowError(
            "OCR needs rapidocr + onnxruntime — pip install "
            "circuitflow[vision] (onnxruntime has no Python 3.15 wheel "
            "yet), or pytesseract with the tesseract binary installed")
    return out


def _remove_snipbg(pil: Any) -> Optional[bytes]:
    try:
        import snipbg
    except ImportError:
        return None
    buffer = io.BytesIO()
    pil.save(buffer, format="PNG")
    return snipbg.remove(buffer.getvalue())


def _remove_rembg(pil: Any) -> Optional[bytes]:
    try:
        from rembg import remove
    except ImportError:
        return None
    buffer = io.BytesIO()
    pil.save(buffer, format="PNG")
    out = remove(buffer.getvalue())
    return out if isinstance(out, (bytes, bytearray)) else None


def remove_background(image: ImageLike) -> Dict[str, Any]:
    """Cut the subject out; returns the canvas modify shape (PNG bytes).

    The first run of the snipbg backend downloads its model (~170MB,
    cached under snipbg.cache_dir()) — that is the one-time cost of a
    pip-only install.
    """
    pil = _to_image(image)
    png = _remove_snipbg(pil) or _remove_rembg(pil)
    if png is None:
        raise CircuitFlowError(
            "remove-background needs snipbg + onnxruntime — pip install "
            "circuitflow[vision] (or rembg[cpu])")
    from PIL import Image
    return _result(Image.open(io.BytesIO(bytes(png))).convert("RGBA"))


__all__ = ["ocr", "remove_background"]
