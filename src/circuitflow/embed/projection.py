"""Projection service: one owner of parse; code editor and canvas subscribe.

Live rules: parse on keystroke (debounced); parse error keeps the LAST GOOD
projection (dimmed, never punish incomplete code); parse ok → stable diff
by function name + span; auto-place policy: author positions stay, new
nodes placed by flow layout and written to LAYOUT; 'Tidy' is explicit,
never automatic. Desktop flows read left→right, phone top→down — a
property of the projection's layout, not of the file.
"""


def project(source: str, layout: dict | None = None):
    """Flow + spans for the canvas. Build phase 3."""
    raise NotImplementedError("build phase 3")
