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


# ── Detect ops — OpenCV primary, numpy fallback ────────────────────────────
#
# OpenCV is the primary backend (one pip package, also dragged in by
# RapidOCR under [vision]). Where it is absent but numpy+Pillow exist —
# notably the iOS bundled runtime, which carries both and neither cv2
# nor skimage — the detect ops fall back to numpy implementations:
# Sobel edges (single-threshold: no Canny hysteresis), Otsu masking,
# Moore boundary tracing + Douglas-Peucker approximation. Same output
# shapes; slightly different numbers. The fallback is honest
# approximation, not a silent degradation: update this comment if it
# ever becomes the primary path somewhere.

def _cv2_or_none():
    try:
        return _cv2()
    except CircuitFlowError:
        return None


def _numpy():
    try:
        import numpy as np
    except ImportError:
        raise CircuitFlowError(
            "this image op needs a backend — pip install circuitflow[images] "
            "(OpenCV), or numpy for the fallback path")
    return np


def _gray_np(image: ImageLike):
    np = _numpy()
    return np.asarray(_to_image(image).convert("L"))


def canny(image: ImageLike, low: int = 50, high: int = 150) -> Dict[str, Any]:
    Image = _pil()
    cv2 = _cv2_or_none()
    if cv2 is not None:
        return _result(Image.fromarray(cv2.Canny(_to_gray(image), low, high)))
    return _result(Image.fromarray(_sobel_edges(image, low)))


def _sobel_edges(image: ImageLike, low: int):
    np = _numpy()
    gray = _gray_np(image).astype("float32")
    padded = np.pad(gray, 1, mode="edge")
    gx = (padded[:-2, 2:] + 2 * padded[1:-1, 2:] + padded[2:, 2:]
          - padded[:-2, :-2] - 2 * padded[1:-1, :-2] - padded[2:, :-2]) / 4.0
    gy = (padded[2:, :-2] + 2 * padded[2:, 1:-1] + padded[2:, 2:]
          - padded[:-2, :-2] - 2 * padded[:-2, 1:-1] - padded[:-2, 2:]) / 4.0
    mag = np.sqrt(gx * gx + gy * gy)
    edges = np.where(mag >= low, 255, 0).astype("uint8")
    return edges


def edge_detect(image: ImageLike, low: int = 50, high: int = 150) -> Dict[str, Any]:
    """The canvas edge-detect op — Canny edges, same as `canny` here."""
    return canny(image, low, high)


def threshold(image: ImageLike, thresh: int = 127, maxval: int = 255) -> Dict[str, Any]:
    Image = _pil()
    cv2 = _cv2_or_none()
    if cv2 is not None:
        _, binary = cv2.threshold(_to_gray(image), thresh, maxval, cv2.THRESH_BINARY)
        return _result(Image.fromarray(binary))
    np = _numpy()
    binary = np.where(_gray_np(image) > thresh, maxval, 0).astype("uint8")
    return _result(Image.fromarray(binary))


def _object_mask(image: ImageLike, cv2: Any):
    """Binarize so objects are foreground and the border is background —
    findContours on raw grayscale treats the whole frame as one object
    and every drawn shape as a hole."""
    gray = _to_gray(image)
    _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    border = [mask[0, :], mask[-1, :], mask[:, 0], mask[:, -1]]
    import numpy as np
    if float(np.concatenate(border).mean()) > 127:
        mask = cv2.bitwise_not(mask)
    return mask


def _otsu_level(gray: Any) -> int:
    import numpy as np
    hist = np.bincount(gray.ravel(), minlength=256).astype("float64")
    total = gray.size
    if total == 0:
        return 127
    weights = np.cumsum(hist)
    means = np.cumsum(hist * np.arange(256))
    mean_total = means[-1]
    with np.errstate(invalid="ignore", divide="ignore"):
        between = (mean_total * weights - means * total) ** 2 / (weights * (total - weights))
    between = np.where(np.isnan(between), -1, between)
    return int(np.argmax(between))


def _mask_np(image: ImageLike):
    """Boolean object mask (True = object), border-as-background."""
    np = _numpy()
    gray = _gray_np(image)
    mask = gray > _otsu_level(gray)
    border = np.concatenate([mask[0, :], mask[-1, :], mask[:, 0], mask[:, -1]])
    if border.size and float(border.mean()) > 0.5:
        mask = ~mask
    return mask


_DIRS = [(0, -1), (-1, -1), (-1, 0), (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1)]


def _trace_boundary(component: set) -> List[Tuple[int, int]]:
    """Moore-neighbor trace of a component's outer boundary, clockwise.

    Points are (row, col). Starts at the topmost-leftmost pixel, whose
    west neighbour is background by construction; stops via Jacob's
    criterion (re-entering the start pixel from the initial direction),
    with a hard iteration bound as a safety net.
    """
    start = min(component)
    boundary = [start]
    current = start
    back_dir = 0  # west
    for _ in range(len(component) * 4 + 16):
        found = None
        found_dir = None
        last_bg = back_dir
        for k in range(1, 9):
            d = (back_dir + k) % 8
            dy, dx = _DIRS[d]
            cand = (current[0] + dy, current[1] + dx)
            if cand in component:
                found, found_dir = cand, d
                break
            last_bg = d
        if found is None:
            break
        if found == start and found_dir == 4 and len(boundary) > 2:
            break  # Jacob: re-entered start heading east, as at the start
        boundary.append(found)
        back_vec = (_DIRS[last_bg][0] - _DIRS[found_dir][0],
                    _DIRS[last_bg][1] - _DIRS[found_dir][1])
        back_dir = _DIRS.index(back_vec)
        current = found
        if current == start and len(boundary) > 2 and back_dir == 0:
            break
    # drop consecutive duplicates (thin shapes can revisit a pixel)
    cleaned = [p for i, p in enumerate(boundary) if i == 0 or p != boundary[i - 1]]
    return cleaned


def _simplify_open(chain: List[Tuple[int, int]], epsilon: float) -> List[Tuple[int, int]]:
    """Douglas-Peucker on an OPEN chain (endpoints always kept)."""
    if len(chain) < 3:
        return list(chain)
    keep = {0, len(chain) - 1}
    stack = [(0, len(chain) - 1)]
    while stack:
        lo, hi = stack.pop()
        if hi - lo < 2:
            continue
        ax, ay = chain[lo][1], chain[lo][0]
        bx, by = chain[hi][1], chain[hi][0]
        dx, dy = bx - ax, by - ay
        norm = (dx * dx + dy * dy) ** 0.5
        worst, worst_at = -1.0, -1
        for i in range(lo + 1, hi):
            px, py = chain[i][1] - ax, chain[i][0] - ay
            dist = abs(py * dx - px * dy) / norm if norm else (
                (px * px + py * py) ** 0.5)
            if dist > worst:
                worst, worst_at = dist, i
        if worst > epsilon and worst_at > 0:
            keep.add(worst_at)
            stack.append((lo, worst_at))
            stack.append((worst_at, hi))
    return [chain[i] for i in sorted(keep)]


def _simplify(points: List[Tuple[int, int]], epsilon: float) -> List[Tuple[int, int]]:
    """Douglas-Peucker on a CLOSED trace: split at the point farthest
    from the start (a chord from a point to itself is degenerate and
    would collapse the whole loop), simplify both open halves."""
    if len(points) < 3:
        return list(points)
    x0, y0 = points[0][1], points[0][0]
    far = max(range(len(points)),
              key=lambda i: (points[i][1] - x0) ** 2 + (points[i][0] - y0) ** 2)
    if far == 0:
        return list(points)
    half_a = _simplify_open(points[:far + 1], epsilon)
    half_b = _simplify_open(points[far:] + [points[0]], epsilon)
    return half_a[:-1] + half_b[:-1]


def _polygon_area(points: Sequence[Tuple[int, int]]) -> float:
    area = 0.0
    for i, (y1, x1) in enumerate(points):
        y2, x2 = points[(i + 1) % len(points)]
        area += x1 * y2 - x2 * y1
    return abs(area) / 2.0


def _fallback_polygons(image: ImageLike) -> List[Dict[str, Any]]:
    """One entry per foreground component: approximated polygon + metrics.
    Points are [x, y] like the OpenCV path's."""
    np = _numpy()
    mask = _mask_np(image)
    visited = np.zeros(mask.shape, dtype=bool)
    polygons: List[Dict[str, Any]] = []
    rows, cols = np.nonzero(mask)
    for r0, c0 in zip(rows.tolist(), cols.tolist()):
        if visited[r0, c0]:
            continue
        # flood-fill this component (4-connectivity)
        component = set()
        stack = [(r0, c0)]
        visited[r0, c0] = True
        while stack:
            y, x = stack.pop()
            component.add((y, x))
            for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                ny, nx = y + dy, x + dx
                if (0 <= ny < mask.shape[0] and 0 <= nx < mask.shape[1]
                        and mask[ny, nx] and not visited[ny, nx]):
                    visited[ny, nx] = True
                    stack.append((ny, nx))
        trace = _trace_boundary(component)
        if len(trace) < 2:
            continue
        perimeter = sum(
            ((trace[(i + 1) % len(trace)][0] - trace[i][0]) ** 2
             + (trace[(i + 1) % len(trace)][1] - trace[i][1]) ** 2) ** 0.5
            for i in range(len(trace)))
        approx = _simplify(trace, 0.02 * perimeter or 1.0)
        ys = [p[0] for p in component]
        xs = [p[1] for p in component]
        bbox = [min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1]
        polygons.append({
            "points": [[int(x), int(y)] for y, x in approx][:50],
            "vertices": len(approx),
            "area": _polygon_area(trace),
            "bbox": bbox,
            "center": [(bbox[0] + bbox[2] / 2.0), (bbox[1] + bbox[3] / 2.0)],
            "radius": (bbox[2] + bbox[3]) / 4.0,
        })
    return polygons


def _cv2_polygons(image: ImageLike, cv2: Any) -> List[Dict[str, Any]]:
    contours, _ = cv2.findContours(_object_mask(image, cv2), cv2.RETR_EXTERNAL,
                                   cv2.CHAIN_APPROX_SIMPLE)
    polygons = []
    for contour in contours:
        peri = cv2.arcLength(contour, True)
        approx = cv2.approxPolyDP(contour, 0.02 * peri or 1.0, True)
        x, y, w, h = cv2.boundingRect(contour)
        (cx, cy), radius = cv2.minEnclosingCircle(contour)
        polygons.append({
            "points": [[int(p[0][0]), int(p[0][1])] for p in approx][:50],
            "vertices": len(approx),
            "area": float(cv2.contourArea(contour)),
            "bbox": [int(x), int(y), int(w), int(h)],
            "center": [float(cx), float(cy)],
            "radius": float(radius),
        })
    return polygons


def _polygons(image: ImageLike) -> List[Dict[str, Any]]:
    cv2 = _cv2_or_none()
    if cv2 is not None:
        return _cv2_polygons(image, cv2)
    return _fallback_polygons(image)


def find_contours(image: ImageLike) -> Dict[str, Any]:
    """Contour outlines: each with an approximated polygon, area, and bbox."""
    found = [{k: p[k] for k in ("points", "area", "bbox")} for p in _polygons(image)]
    return {"type": "data", "value": found, "count": len(found),
            "text": "%d contour(s)" % len(found)}


def detect_shapes(image: ImageLike) -> Dict[str, Any]:
    """Classify each contour's shape by its approximated polygon."""
    found: List[Dict[str, Any]] = []
    for poly in _polygons(image):
        vertices, area, bbox = poly["vertices"], poly["area"], poly["bbox"]
        w, h = bbox[2], bbox[3]
        points = poly["points"]
        peri = sum(
            ((points[(i + 1) % len(points)][0] - points[i][0]) ** 2
             + (points[(i + 1) % len(points)][1] - points[i][1]) ** 2) ** 0.5
            for i in range(len(points))) if len(points) > 2 else 0.0
        circularity = (4 * 3.14159265 * area / (peri * peri)) if peri else 0.0
        if vertices == 3:
            shape, extra = "triangle", {}
        elif vertices == 4:
            shape = "rectangle" if abs(w - h) > 2 else "square"
            extra = {}
        elif vertices > 8 or circularity >= 0.85:
            shape = "circle"
            extra = {"center": [round(float(poly["center"][0]), 1),
                                round(float(poly["center"][1]), 1)],
                     "radius": round(float(poly["radius"]), 1)}
        else:
            shape = "polygon"
            extra = {"vertices": vertices}
        found.append({"shape": shape, "area": area, "bbox": bbox, **extra})
    return {"type": "data", "value": found, "count": len(found),
            "text": "%d shape(s)" % len(found)}


__all__ = [
    "resize", "rotate", "flip", "crop", "convert", "strip_metadata",
    "watermark", "layers", "favicon_set", "app_icon_set",
    "canny", "edge_detect", "threshold", "find_contours", "detect_shapes",
]
