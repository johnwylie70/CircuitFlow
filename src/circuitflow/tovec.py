"""The tovec node — raster image to SVG vector artwork.

`pip install circuitflow[tovec]` (vtracer). Accepts a path, encoded
bytes, or a PIL Image; returns the canvas shape
``{"value": svg, "svg": svg}``.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any, Dict, Union

from .debuglog import get_logger
from .imgops import _to_image
from .models.base import CircuitFlowError

_log = get_logger("tovec")

ImageLike = Union[str, Path, bytes, bytearray, Any]


def to_svg(image: ImageLike) -> Dict[str, Any]:
    """Vectorise an image to an SVG string (vtracer, colour mode)."""
    try:
        import vtracer
    except ImportError:
        raise CircuitFlowError(
            "to-vector needs vtracer — pip install circuitflow[tovec]")
    im = _to_image(image).convert("RGBA")
    buffer = io.BytesIO()
    im.save(buffer, format="PNG")
    svg = vtracer.convert_bytes(buffer.getvalue())
    if isinstance(svg, bytes):
        svg = svg.decode("utf-8")
    return {"value": svg, "svg": svg}


# The node's own name, as a verb.
raster_to_svg = to_svg

__all__ = ["to_svg", "raster_to_svg"]
