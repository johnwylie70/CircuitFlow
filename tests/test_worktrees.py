"""Worktrees: isolation, onboarding strategies and safe release."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from circuitflow import Worktree
from circuitflow.models.base import CircuitFlowError
from circuitflow.worktrees import list_worktrees, onboard_worktree, safe_key


def _repo(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.t"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, check=True)
    (tmp_path / "a.txt").write_text("a")
    (tmp_path / ".gitignore").write_text("node_modules/\n.env\n")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp_path, check=True)
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "pkg.js").write_text("pkg")
    (tmp_path / ".env").write_text("SECRET=1")
    (tmp_path / "scratch.txt").write_text("untracked work")
    return tmp_path


def test_symlink_is_the_default_strategy_and_context_manager_releases(tmp_path):
    root = _repo(tmp_path)
    tree = Worktree(root, "feature-x", onboard="symlink")
    with tree as entered:
        assert entered is tree
        assert tree.path == root.resolve() / ".circuitflow" / "worktrees" / "feature-x"
        assert tree.branch == "worktree/feature-x"
        assert (tree.path / ".git").exists()
        assert (tree.path / "node_modules").is_symlink()
        assert (tree.path / "node_modules" / "pkg.js").read_text() == "pkg"
        assert (tree.path / ".env").is_symlink()
        assert (tree.path / "scratch.txt").is_symlink()
        assert (tree.path / "node_modules").resolve() == root.resolve() / "node_modules"
        assert tree.onboard_summary["mode"] == "symlink"
        assert "node_modules/" in tree.onboard_summary["linked"]
        assert "scratch.txt" in tree.onboard_summary["linked"]
    # Onboarded symlink entries are baseline state, so the tree releases cleanly.
    assert not tree.path.exists()
    # A tracked edit or newly created file still keeps the tree.
    dirty = Worktree(root, "dirty-x", onboard="none").create()
    (dirty.path / "new.txt").write_text("agent work")
    assert dirty.release() is False
    assert dirty.path.exists()


def test_onboard_modes_copy_and_none(tmp_path):
    root = _repo(tmp_path)
    copy_tree = Worktree(root, "copy-x", onboard="copy").create()
    assert (copy_tree.path / "node_modules" / "pkg.js").read_text() == "pkg"
    assert not (copy_tree.path / "node_modules").is_symlink()
    assert not (copy_tree.path / ".env").is_symlink()
    copy_tree.release()

    none_tree = Worktree(root, "none-x", onboard="none").create()
    assert not (none_tree.path / "node_modules").exists()
    assert (none_tree.onboard_summary or {}).get("mode") == "none"
    none_tree.release()


def test_cow_and_invalid_mode(tmp_path):
    root = _repo(tmp_path)
    tree = Worktree(root, "cow-x", onboard="cow").create()
    assert (tree.path / "node_modules" / "pkg.js").read_text() == "pkg"
    assert not (tree.path / "node_modules").is_symlink()
    with pytest.raises(ValueError):
        Worktree(root, "bad", onboard="magic")
    with pytest.raises(ValueError):
        onboard_worktree(root, tree.path, mode="magic")


def test_create_reuses_existing_branch_and_worktree(tmp_path):
    root = _repo(tmp_path)
    first = Worktree(root, "reuse", branch="custom/branch", onboard="none").create()
    assert first.created and not first.existed
    second = Worktree(root, "reuse", branch="custom/branch", onboard="none").create()
    assert second.existed and not second.created
    assert first.release() is True
    # Branch is kept, so creating again reattaches it without -b.
    third = Worktree(root, "reuse", branch="custom/branch", onboard="none").create()
    assert (third.path / "a.txt").read_text() == "a"


def test_dirty_tree_is_preserved_and_list_shows_trees(tmp_path):
    root = _repo(tmp_path)
    tree = Worktree(root, "dirty", onboard="none").create()
    names = {entry["branch"] for entry in list_worktrees(root)}
    assert "worktree/dirty" in names
    (tree.path / "a.txt").write_text("changed")
    assert tree.release() is False
    assert tree.path.exists()
    (tree.path / "a.txt").write_text("a")
    assert tree.release() is True
    assert not tree.path.exists()


def test_missing_git_repo_reports_clear_error(tmp_path):
    with pytest.raises(CircuitFlowError, match="git worktree add failed"):
        Worktree(tmp_path, "nope").create()


def test_safe_key_sanitizes():
    assert safe_key("my feature / 1") == "my-feature-1"
    assert safe_key("") == "worktree"
