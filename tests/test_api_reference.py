"""API Reference coverage: public __all__ names must appear in docs/api*.md."""

from __future__ import annotations

import importlib
import pkgutil
import re
from pathlib import Path

import circuitflow
import circuitflow.evalkit
import circuitflow.guardrails
import circuitflow.telemetry

ROOT = Path(__file__).resolve().parent.parent


def _api_text() -> str:
    return "\n".join(
        p.read_text(encoding="utf-8")
        for p in sorted((ROOT / "docs").glob("api*.md"))
    )


def test_api_reference_files_exist():
    for name in ("api.md", "api-core.md", "api-models.md", "api-evals.md", "api-runtime.md"):
        path = ROOT / "docs" / name
        assert path.is_file(), name
        assert path.read_text(encoding="utf-8").strip(), name


def test_every_public_module_export_is_in_api_reference():
    text = _api_text()
    missing = []
    for n in getattr(circuitflow, "__all__", []):
        if n not in text:
            missing.append(("circuitflow", n))
    for info in sorted(pkgutil.iter_modules(circuitflow.__path__), key=lambda m: m.name):
        name = info.name
        if name.startswith("_") or name in {"__main__", "fleet_ui"}:
            continue
        try:
            module = importlib.import_module("circuitflow." + name)
        except Exception:
            continue
        for n in getattr(module, "__all__", []) or []:
            if n not in text:
                missing.append((name, n))
    assert missing == [], missing


def test_api_reference_includes_signatures_and_parameters():
    text = _api_text()
    # Core public callables carry signature code blocks and parameter tables.
    for needle in ("def evaluate(", "def llm_judge(", "def configure_telemetry(", "| Parameter | Type | Default | Kind |"):
        assert needle in text


def test_api_reference_heading_anchors_are_unique_per_page():
    """GitHub-style heading slugs must not repeat on a page (wrong deep links)."""
    for path in sorted((ROOT / "docs").glob("api*.md")):
        seen: dict = {}
        in_fence = False
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("```"):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            match = re.match(r"^#{1,3}\s+(.+)$", line)
            if not match:
                continue
            slug = re.sub(r"[^\w\s-]", "", match.group(1).lower()).strip()
            slug = re.sub(r"\s+", "-", slug)
            if not slug:
                continue
            assert slug not in seen, (
                f"{path.name}: duplicate heading anchor #{slug}: "
                f"{seen[slug]!r} and {match.group(1)!r}"
            )
            seen[slug] = match.group(1)
