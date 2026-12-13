"""The imgops node — deterministic image operations, backend-picked.

`pip install circuitflow[images]` (Pillow + opencv-python-headless).
Backend choice follows the design's backend table (§17): Pillow for
resize/crop/rotate/flip/convert/layers/watermark/strip-metadata and the
icon sets; OpenCV for canny/threshold/contours/shapes, which Pillow
cannot do. (scikit-image was evaluated as the detect backend and
rejected on evidence: skimage+scipy installs larger than
opencv-python-headless, which the [vision] extra's RapidOCR already
depends on.) Every function accepts a path, encoded bytes, or a PIL Image,
and single-image ops return the canvas shape
``{"type": "image", "imageData": <bytes>, "outputExt": ..., "outputMimeType": ...}``
— which `save.files` writes directly. Detect ops return
``{"type": "data", "value": [...], "count": n}``.

The Apple-only canvas ops (detect-faces, document-scan, …) have no
backend here and are deliberately absent — a named absence, not a guess.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from .debuglog import get_logger
from .models.base import CircuitFlowError

_log = get_logger("imgops")

ImageLike = Union[str, Path, bytes, bytearray, Any]


def _pil():
    try:
        from PIL import Image
    except ImportError:
        raise CircuitFlowError(
            "image ops need Pillow — pip install circuitflow[images]")
    return Image


def _cv2():
    try:
        import cv2  # noqa: F401
    except ImportError:
        raise CircuitFlowError(
            "this image op needs OpenCV — pip install circuitflow[images]")
    import cv2
    return cv2


def _to_image(image: ImageLike):
    Image = _pil()
    if isinstance(image, Image.Image):
        return image
    if isinstance(image, (bytes, bytearray)):
        return Image.open(io.BytesIO(bytes(image)))
    return Image.open(Path(image))


def _result(im: Any, fmt: str = "PNG") -> Dict[str, Any]:
    fmt = fmt.upper()
    buffer = io.BytesIO()
    if fmt == "JPEG" and im.mode not in ("RGB", "L"):
        im = im.convert("RGB")
    im.save(buffer, format=fmt)
    return {
        "type": "image",
        "imageData": buffer.getvalue(),
        "outputExt": fmt.lower(),
        "outputMimeType": "image/%s" % ("jpeg" if fmt == "JPEG" else fmt.lower()),
    }


def _to_gray(image: ImageLike):
    """PIL image → OpenCV single-channel numpy array."""
    cv2 = _cv2()
    pil = _to_image(image).convert("RGB")
    import numpy as np
    return cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2GRAY)


def resize(image: ImageLike, width: Optional[int] = None,
           height: Optional[int] = None) -> Dict[str, Any]:
    """Resize to width×height; one side omitted keeps the aspect ratio."""
    Image = _pil()
    im = _to_image(image)
    if width is None and height is None:
        raise ValueError("resize() needs width= or height=")
    if width is None or height is None:
        ratio = im.width / im.height
        width = width or round(height * ratio)  # type: ignore[operator]
        height = height or round(width / ratio)  # type: ignore[operator]
    return _result(im.resize((int(width), int(height)), Image.LANCZOS))


def rotate(image: ImageLike, degrees: float, expand: bool = True) -> Dict[str, Any]:
    return _result(_to_image(image).rotate(degrees, expand=expand))


def flip(image: ImageLike, horizontal: bool = False, vertical: bool = False) -> Dict[str, Any]:
    Image = _pil()
    im = _to_image(image)
    if horizontal:
        im = im.transpose(Image.FLIP_LEFT_RIGHT)
    if vertical:
        im = im.transpose(Image.FLIP_TOP_BOTTOM)
    return _result(im)


def crop(image: ImageLike, x: int, y: int, width: int, height: int) -> Dict[str, Any]:
    """Crop the (x, y, width, height) box."""
    return _result(_to_image(image).crop((x, y, x + width, y + height)))


def convert(image: ImageLike, format: str = "PNG") -> Dict[str, Any]:
    return _result(_to_image(image), format)


def strip_metadata(image: ImageLike, format: str = "PNG") -> Dict[str, Any]:
    """Re-encode from raw pixels — EXIF and friends do not survive."""
    Image = _pil()
    im = _to_image(image)
    clean = Image.new(im.mode, im.size)
    clean.paste(im)
    return _result(clean, format)


def watermark(image: ImageLike, mark: ImageLike,
              position: Tuple[int, int] = (0, 0), opacity: float = 1.0) -> Dict[str, Any]:
    """Composite `mark` onto `image` at (x, y) with the given opacity."""
    base = _to_image(image).convert("RGBA")
    overlay = _to_image(mark).convert("RGBA")
    if opacity < 1.0:
        alpha = overlay.split()[3].point(lambda a: int(a * opacity))
        overlay.putalpha(alpha)
    base.alpha_composite(overlay, dest=tuple(position))
    return _result(base)


def layers(images: Sequence[ImageLike], background: Optional[ImageLike] = None,
           positions: Optional[Sequence[Tuple[int, int]]] = None) -> Dict[str, Any]:
    """Composite images back-to-front (first is rearmost, as on canvas).

    `background` (path/bytes/Image) sits under everything; absent, the
    canvas is the first image's size, transparent where nothing covers it.
    """
    converted = [_to_image(i).convert("RGBA") for i in images]
    if background is not None:
        canvas = _to_image(background).convert("RGBA")
    elif converted:
        canvas = converted[0].copy()
        converted = converted[1:]
    else:
        raise ValueError("layers() needs at least one image")
    for index, layer in enumerate(converted):
        position = (positions[index] if positions and index < len(positions)
                    else (0, 0))
        canvas.alpha_composite(layer, dest=tuple(position))
    return _result(canvas)


def _icon_set(image: ImageLike, sizes: Sequence[int], prefix: str) -> List[Dict[str, Any]]:
    Image = _pil()
    source = _to_image(image)
    out: List[Dict[str, Any]] = []
    for size in sizes:
        resized = source.resize((size, size), Image.LANCZOS)
        buffer = io.BytesIO()
        resized.save(buffer, format="PNG")
        out.append({
            "name": "%s-%d.png" % (prefix, size), "size": size,
            "imageData": buffer.getvalue(),
            "outputExt": "png", "outputMimeType": "image/png",
        })
    return out


def favicon_set(image: ImageLike,
                sizes: Sequence[int] = (16, 32, 48, 64, 128, 180, 192, 512)
                ) -> List[Dict[str, Any]]:
    """A favicon/app-icon set: named PNGs `save.files` writes as-is."""
    return _icon_set(image, sizes, "favicon")


def app_icon_set(image: ImageLike,
                 sizes: Sequence[int] = (1024, 512, 384, 256, 192, 180, 167,
                                        152, 120, 87, 80, 58, 40, 29)
                 ) -> List[Dict[str, Any]]:
    return _icon_set(image, sizes, "app-icon")


# ── OpenCV detect ops ───────────────────────────────────────────────────────

def canny(image: ImageLike, low: int = 50, high: int = 150) -> Dict[str, Any]:
    cv2 = _cv2()
    Image = _pil()
    edges = cv2.Canny(_to_gray(image), low, high)
    return _result(Image.fromarray(edges))


def edge_detect(image: ImageLike, low: int = 50, high: int = 150) -> Dict[str, Any]:
    """The canvas edge-detect op — Canny edges, same as `canny` here."""
    return canny(image, low, high)


def threshold(image: ImageLike, thresh: int = 127, maxval: int = 255) -> Dict[str, Any]:
    cv2 = _cv2()
    Image = _pil()
    _, binary = cv2.threshold(_to_gray(image), thresh, maxval, cv2.THRESH_BINARY)
    return _result(Image.fromarray(binary))


def _object_mask(image: ImageLike):
    """Binarize so objects are foreground and the border is background —
    findContours on raw grayscale treats the whole frame as one object
    and every drawn shape as a hole."""
    cv2 = _cv2()
    gray = _to_gray(image)
    _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    border = [mask[0, :], mask[-1, :], mask[:, 0], mask[:, -1]]
    import numpy as np
    if float(np.concatenate(border).mean()) > 127:
        mask = cv2.bitwise_not(mask)
    return mask


def find_contours(image: ImageLike) -> Dict[str, Any]:
    """Contour outlines: each with an approximated polygon, area, and bbox."""
    cv2 = _cv2()
    contours, _ = cv2.findContours(_object_mask(image), cv2.RETR_EXTERNAL,
                                   cv2.CHAIN_APPROX_SIMPLE)
    found: List[Dict[str, Any]] = []
    for contour in contours:
        peri = cv2.arcLength(contour, True)
        approx = cv2.approxPolyDP(contour, 0.02 * peri or 1.0, True)
        points = [[int(p[0][0]), int(p[0][1])] for p in approx][:50]
        x, y, w, h = cv2.boundingRect(contour)
        found.append({
            "points": points, "area": float(cv2.contourArea(contour)),
            "bbox": [int(x), int(y), int(w), int(h)],
        })
    return {"type": "data", "value": found, "count": len(found),
            "text": "%d contour(s)" % len(found)}


def detect_shapes(image: ImageLike) -> Dict[str, Any]:
    """Classify each contour's shape by its approximated polygon."""
    cv2 = _cv2()
    contours, _ = cv2.findContours(_object_mask(image), cv2.RETR_EXTERNAL,
                                   cv2.CHAIN_APPROX_SIMPLE)
    found: List[Dict[str, Any]] = []
    for contour in contours:
        peri = cv2.arcLength(contour, True)
        approx = cv2.approxPolyDP(contour, 0.02 * peri or 1.0, True)
        vertices = len(approx)
        area = float(cv2.contourArea(contour))
        x, y, w, h = cv2.boundingRect(contour)
        if vertices == 3:
            shape, extra = "triangle", {}
        elif vertices == 4:
            shape = "rectangle" if abs(w - h) > 2 else "square"
            extra = {}
        elif vertices > 8:
            (cx, cy), radius = cv2.minEnclosingCircle(contour)
            shape = "circle"
            extra = {"center": [round(float(cx), 1), round(float(cy), 1)],
                     "radius": round(float(radius), 1)}
        else:
            shape = "polygon"
            extra = {"vertices": vertices}
        found.append({"shape": shape, "area": area,
                      "bbox": [int(x), int(y), int(w), int(h)], **extra})
    return {"type": "data", "value": found, "count": len(found),
            "text": "%d shape(s)" % len(found)}


__all__ = [
    "resize", "rotate", "flip", "crop", "convert", "strip_metadata",
    "watermark", "layers", "favicon_set", "app_icon_set",
    "canny", "edge_detect", "threshold", "find_contours", "detect_shapes",
]
