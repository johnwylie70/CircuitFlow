"""The stdlib node functions — the Tier-1 catalog's core tier.

files(dir) → FileDescriptor list (a loop's default iterable); save(items,
destination, naming=...); wait(seconds); env(name); ui_confirm/message/
choice/form/file (CLI prompts v1, interrupt() under [langgraph]); http.*
primitives. Everything doable with the standard library lives here, so
circuitflow core installs with nothing.

Extras (circuitflow[x]) add the rest of the catalog: [ai] pydantic-ai /
provider SDKs, [langgraph], [data] pandas, [db] sqlalchemy, [stores] chroma,
[mcp], [images] pillow/opencv, [vision], [http] httpx, [notify], [docs],
[serve] fastapi, [cron]. Canvas-only node types (display, web, 3d, notes)
are not in Python at all — markers in the Python view.
"""
