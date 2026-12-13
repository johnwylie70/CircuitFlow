"""The pdf node — render HTML to PDF bytes.

`pip install circuitflow[docs]` (weasyprint, which also needs the
pango system libraries). Fails with a named error naming the extra
when absent. The report node (AI-generated markdown) is an @agent
call, not a library function; render its output with `render`.
"""

from __future__ import annotations

from typing import Any, Optional

from .debuglog import get_logger
from .models.base import CircuitFlowError

_log = get_logger("pdf")


def render(html: str, base_url: Optional[str] = None) -> bytes:
    """HTML string → PDF bytes."""
    try:
        from weasyprint import HTML
    except ImportError:
        raise CircuitFlowError(
            "PDF rendering needs weasyprint — pip install circuitflow[docs]")
    return HTML(string=html, base_url=base_url).write_pdf()


__all__ = ["render"]
