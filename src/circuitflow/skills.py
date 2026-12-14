"""Skills — filesystem packages of standing instructions for a step.

A skill is a folder (conventionally `skills/<name>/SKILL.md`) whose
markdown carries frontmatter `name`/`description` and a body of
domain instructions. `load_skills` reads them; `@agent(skills=...)`
and `@harness(skills=...)` append the bodies to the prompt/brief:

    @agent(model="fast", skills=["skills/billing", "skills/tone"])
    def support(ticket: dict) -> str: ...

Skills are files, versioned with the project like briefs — editing
expertise never touches flow code. Frontmatter is the tiny
`key: value` subset every SKILL.md uses; a file without it falls back
to its first heading as the name and its first paragraph as the
description.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Union

from .models.base import CircuitFlowError


@dataclass
class Skill:
    name: str
    description: str
    body: str
    path: str = ""


def _parse_skill_file(path: Path) -> Skill:
    text = path.read_text(encoding="utf-8")
    meta: Dict[str, str] = {}
    body = text
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        for index, line in enumerate(lines[1:], 1):
            if line.strip() == "---":
                body = "\n".join(lines[index + 1:]).strip()
                break
            if ":" in line:
                key, _, value = line.partition(":")
                meta[key.strip()] = value.strip()
    body = body.strip()
    name = meta.get("name") or path.parent.name
    description = meta.get("description", "")
    if not description and body:
        for chunk in body.split("\n\n"):
            chunk = chunk.strip()
            if chunk and not chunk.startswith("#"):
                description = " ".join(chunk.split())[:200]
                break
    return Skill(name=name, description=description, body=body, path=str(path))


def load_skills(*paths: Union[str, Path]) -> List[Skill]:
    """Load skills from files or folders (each folder's SKILL.md)."""
    skills: List[Skill] = []
    for raw in paths or ():
        path = Path(raw)
        candidate = path / "SKILL.md" if path.is_dir() else path
        if not candidate.is_file():
            raise CircuitFlowError(
                "skill not found: %s (expected a SKILL.md file or a folder containing one)"
                % candidate)
        skills.append(_parse_skill_file(candidate))
    return skills


def _coerce_skills(spec: Any) -> List[Skill]:
    if not spec:
        return []
    if isinstance(spec, Skill):
        return [spec]
    items = list(spec)
    loaded: List[Skill] = []
    paths = []
    for item in items:
        if isinstance(item, Skill):
            loaded.append(item)
        else:
            paths.append(item)
    return loaded + (load_skills(*paths) if paths else [])


def render_skills(skills: Sequence[Skill]) -> str:
    """The prompt section for a set of skills (empty string when none)."""
    if not skills:
        return ""
    parts = ["## Skills available"]
    for skill in skills:
        parts.append("### %s\n%s" % (skill.name, skill.body))
    return "\n\n".join(parts)


__all__ = ["Skill", "load_skills", "render_skills"]
