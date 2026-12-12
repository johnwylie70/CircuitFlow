"""The coding tools: scoped to the project, bounded, structured."""

from __future__ import annotations

import pytest

from circuitflow.harness.tools import (
    Workspace,
    build_tools,
    expand_grants,
    list_files,
    read_file,
    run_shell,
    search_files,
    write_file,
)


@pytest.fixture()
def workspace(tmp_path):
    (tmp_path / "hello.txt").write_text("one\ntwo\nthree\n")
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "mod.py").write_text("def run():\n    return 'needle'\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "junk.js").write_text("needle")
    return Workspace(tmp_path)


def test_a_path_outside_the_project_is_refused(workspace):
    with pytest.raises(ValueError, match="outside the project"):
        workspace.resolve("../escape.txt")
    with pytest.raises(ValueError, match="outside the project"):
        workspace.resolve("/etc/passwd")


def test_read_returns_lines_and_metadata(workspace):
    result = read_file(workspace, "hello.txt")
    assert result["content"] == "one\ntwo\nthree\n"
    assert result["totalLines"] == 3
    assert result["truncated"] is False


def test_read_can_take_a_range(workspace):
    result = read_file(workspace, "hello.txt", offset=2, limit=1)
    assert result["content"] == "two\n"
    assert result["offset"] == 2
    assert result["lineCount"] == 1


def test_reading_a_missing_file_fails_by_name(workspace):
    with pytest.raises(FileNotFoundError, match="nope.txt"):
        read_file(workspace, "nope.txt")


def test_write_creates_folders(workspace):
    result = write_file(workspace, "a/b/c.txt", "hello")
    assert result == {"path": "a/b/c.txt", "bytes": 5}
    assert (workspace.root / "a" / "b" / "c.txt").read_text() == "hello"


def test_listing_skips_dependency_folders(workspace):
    result = list_files(workspace, ".", depth=3)
    paths = [entry["path"] for entry in result["entries"]]
    assert "hello.txt" in paths
    assert "pkg/mod.py" in paths
    assert not any("node_modules" in path for path in paths)


def test_search_finds_lines_and_skips_ignored_folders(workspace):
    result = search_files(workspace, "needle")
    assert [hit["path"] for hit in result["hits"]] == ["pkg/mod.py"]
    assert result["hits"][0]["line"] == 2


def test_shell_runs_in_the_project(workspace):
    result = run_shell(workspace, "echo hello-from-shell")
    assert result["exitCode"] == 0
    assert "hello-from-shell" in result["stdout"]


def test_shell_reports_a_failing_command(workspace):
    result = run_shell(workspace, "exit 3")
    assert result["exitCode"] == 3


def test_grants_expand_and_are_bound(workspace):
    assert expand_grants(["files", "shell"]) == ["read", "write", "list", "search", "shell"]
    tools = build_tools(workspace, ["files"])
    assert sorted(tools) == ["list", "read", "search", "write"]
    assert tools["read"](path="hello.txt")["totalLines"] == 3


def test_an_unknown_grant_says_what_exists(workspace):
    with pytest.raises(ValueError, match="available"):
        build_tools(workspace, ["teleport"])


def test_every_tool_schema_carries_its_real_name_and_description(workspace):
    from circuitflow.agent import tool_schema

    for name, handler in build_tools(workspace, ["files", "shell"]).items():
        schema = tool_schema(handler)
        assert schema["function"]["name"] == name
        assert schema["function"]["description"]
        assert schema["function"]["parameters"]["properties"]
