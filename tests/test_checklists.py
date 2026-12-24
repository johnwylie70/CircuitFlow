from circuitflow.checklists import (
    FACTORY_CHECKLISTS, checklist_result, render_checklist,
    resolve_checklist, suggest_checklists,
)


def test_checklists_cover_creation_kinds_with_specific_3d_game_checks():
    ids = [c["id"] for c in FACTORY_CHECKLISTS]
    for needed in ("web", "mobile-app", "app", "game-2d", "game-3d", "3d", "api", "cli", "media", "docs"):
        assert needed in ids
    text = render_checklist("game-3d")
    assert "z-fighting" in text.lower() or "polygon flicker" in text.lower()
    assert "characters/objects look right" in text.lower()
    assert "not too simplistic" in text.lower()
    assert checklist_result("game-3d")["domain"] == "game-3d"


def test_alias_resolution_and_ambiguity():
    assert resolve_checklist("3d game")["id"] == "game-3d"
    assert resolve_checklist("website")["id"] == "web"
    assert resolve_checklist("ios")["id"] == "mobile-app"
    assert resolve_checklist("documentation")["id"] == "docs"
    assert "intentionally out of scope" in render_checklist("docs")
    assert "game-2d" in checklist_result("game")["error"]
    assert len(checklist_result("")["available"]) == len(FACTORY_CHECKLISTS)


def test_suggestions_follow_ticket_text():
    assert "game-3d" in suggest_checklists("Build a 3D game with original characters and animations")
    assert "game-2d" in suggest_checklists("Make a Space Invaders arcade clone with sprites")
    assert "web" in suggest_checklists("A responsive landing page for the product")
    assert "api" in suggest_checklists("Add a REST API endpoint with auth")
    assert "docs" in suggest_checklists("Update the README and docs guide for the new flag")
    assert "docs" not in suggest_checklists("Add a login endpoint with unit tests")
