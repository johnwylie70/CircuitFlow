"""Skills: SKILL.md loading + prompt injection at agent/harness seams."""

from __future__ import annotations

import pytest

from circuitflow import agent, models
from circuitflow.models.base import CircuitFlowError
from circuitflow.skills import load_skills, render_skills


def _write_skill(root, name="billing", description="Billing expertise",
                 body="Always quote policy 4.2 exactly."):
    folder = root / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(
        "---\nname: %s\ndescription: %s\n---\n\n%s\n" % (name, description, body),
        encoding="utf-8")
    return folder


def test_load_skills_frontmatter(tmp_path):
    folder = _write_skill(tmp_path)
    skills = load_skills(folder)
    assert skills[0].name == "billing"
    assert skills[0].description == "Billing expertise"
    assert "policy 4.2" in skills[0].body
    assert "billing" in render_skills(skills)


def test_load_skills_missing_names_path(tmp_path):
    with pytest.raises(CircuitFlowError, match="SKILL.md"):
        load_skills(tmp_path / "nope")


def test_agent_skills_reach_the_prompt(tmp_path):
    folder = _write_skill(tmp_path)
    seen = []

    def reply(messages):
        seen.extend(m.get("content", "") for m in messages)
        return "quoted"

    @agent(model="fast", skills=[str(folder)])
    def support(ticket: str) -> str:
        """Answer."""

    models.configure({"models": {"fast": {"provider": "fake", "reply": reply}}})
    try:
        assert support("where is my refund?") == "quoted"
    finally:
        models.configure({})
    assert any("policy 4.2" in str(c) for c in seen)


def test_skill_without_frontmatter_falls_back(tmp_path):
    folder = tmp_path / "tone"
    folder.mkdir()
    (folder / "SKILL.md").write_text(
        "# Tone\n\nBe warm and brief.\n\nMore detail here.\n", encoding="utf-8")
    skill = load_skills(folder)[0]
    assert skill.name == "tone"
    assert skill.description == "Be warm and brief."


def test_shipped_circuitflow_skill_loads_and_routes_workflow_vs_factory():
    from pathlib import Path

    folder = Path(__file__).resolve().parents[1] / "skills" / "circuitflow"
    skill = load_skills(folder)[0]
    assert skill.name == "circuitflow"
    assert "workflow" in skill.description.lower()
    assert "Route first" in skill.body
    assert "visual workflow document" in skill.body
    assert "headless automation" in skill.body
    assert "workflow is not a factory" in skill.body.lower()
    assert "deterministic stations" in skill.body.lower()
    assert "project=" in skill.body and 'work["worktree"]' in skill.body
    assert "Capability map" in skill.body
    assert "docs/circuitflow" in skill.body
