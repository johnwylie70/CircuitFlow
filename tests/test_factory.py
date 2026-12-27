"""The factory runner, exercised with synthetic tickets and fake stations.

No real tasks, no real models: lane stations are scripted functions, the
board is memory or a temp sqlite file, and the one git test builds a temp
repo. What is under test is the plant mechanics — claim, allocate, walk,
loopback, park, hold, drain, then, report — mirroring Circuitry's factory.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
from pathlib import Path

import pytest

from circuitflow import RetryExhausted, factory, manager, retry, station
from circuitflow.board import MemoryBoard, SqliteBoard
from circuitflow.models.base import Reply, ToolCall
from circuitflow.stations import ROLES, make_station, move_to_lane_station
from support import ScriptedModel


def wait_for(predicate, timeout=10.0, interval=0.02):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


def fake(name, fn):
    fn.__name__ = name
    return fn


def complete(summary="done"):
    def _fn(work):
        return {"exit": "complete", "summary": summary}
    return fake("build", _fn)


def ticket(tid="T1", **extra):
    base = {"id": tid, "title": "Ticket %s" % tid, "status": "Ready", "labels": ["factory-ready"]}
    base.update(extra)
    return base


QUEUE = {"status": "Ready", "label": "factory-ready"}


def approve(tickets):
    return {t["id"]: "done" for t in tickets}


# -- the retry edge ---------------------------------------------------------

def test_retry_loops_back_with_the_findings():
    seen = []

    def step(work):
        seen.append(dict(work))
        return {"draft": len(seen)}

    def judge(result):
        if result["draft"] < 3:
            return {"passed": False, "findings": "fix %d" % result["draft"]}
        return {"passed": True, "findings": ""}

    result = retry(step, judge, {"input": 1}, max_attempts=3)
    assert result == {"draft": 3}
    assert seen[1]["feedback"] == "fix 1"
    assert seen[2]["feedback"] == "fix 2"


def test_retry_checks_success_before_the_cap_and_reports_exhaustion():
    def step(work):
        return {"draft": 1}

    with pytest.raises(RetryExhausted) as caught:
        retry(step, lambda r: {"passed": False, "findings": "no"}, {}, max_attempts=2)
    assert caught.value.attempts == 2
    assert caught.value.findings == "no"
    # Passing on the last allowed attempt still passes.
    assert retry(step, lambda r: True, {}, max_attempts=1) == {"draft": 1}


# -- stations ---------------------------------------------------------------

def test_station_role_preset_carries_the_powers():
    station_obj = make_station("validate")
    assert station_obj.exits == ROLES["validate"]["exits"]
    assert "send_back" in station_obj.exits
    assert station_obj.tools == ROLES["validate"]["tools"]


def test_unknown_role_gets_the_default_harness_powers():
    # Owner, 2026-12-16: "everything is a harness — we just tell the agent,
    # it's just like typing it in chat." The registry seeds powers for the
    # named roles; an unnamed one is still a harness session on the default
    # mechanical set — the git ops (merge, pr, commit…) are told, not refused.
    station_obj = make_station("merge")
    assert station_obj.tools == ("read", "write", "list", "search", "shell")
    assert "complete" in station_obj.exits and "give_up" in station_obj.exits
    assert station_obj.title == "Merge"
    # A tuned station over an unknown role carries its docstring as the extra
    # instruction, exactly like a known role's.
    @station(role="merge")
    def merge(work: dict) -> dict:
        """Merge the done tickets the way the repo's own guide says."""
    assert merge.instructions.startswith("Merge the done tickets")
    assert merge.spec()["role"] == "merge"


def test_route_to_lane_parks_the_ticket_in_the_named_lane():
    # Route-to-lane: explicit parking — the pass ends in the named lane, the
    # then-steps do not run, and the audit trail carries the hop row.
    board = MemoryBoard([ticket()])
    then_ran = []

    def then_step(work):
        then_ran.append(work.get("id"))
        return {"exit": "complete"}

    plant = factory(board=board, project=".", queue=QUEUE, lanes=1,
                    pipeline=[fake("plan", complete()), move_to_lane_station("Design review")],
                    then=[fake("integrate", then_step)],
                    gate="human", gate_handler=approve)
    report = plant.once()
    parked = board.get("T1")
    assert parked["list"] == "Design review"
    assert parked["state"] != "review"  # parked in the lane, not at the gate
    assert then_ran == []  # the pass ended at the park
    assert report["tickets"] == {"T1": "routed"}  # reported as routed, not done
    rows = [e for e in parked["trail"] if isinstance(e, dict)]
    assert rows[-1]["event"] == "routed" and rows[-1]["lane"] == "Design review"


def test_move_to_lane_station_signals_route_and_refuses_an_empty_lane():
    signal = move_to_lane_station("API review")({"id": "T1"})
    assert signal["exit"] == "route" and signal["route"]["to_list"] == "API review"
    refused = move_to_lane_station("")({"id": "T1"})
    assert refused["exit"] == "give_up"


def test_lane_trigger_claims_a_ticket_arriving_in_the_lane():
    # The RECEIVE half: a ticket filed into a trigger lane is work for this
    # factory — the claim loop fires on lane arrival, no queue status needed.
    board = MemoryBoard()
    walked = []

    def build(work):
        walked.append(work.get("id"))
        return {"exit": "complete"}

    plant = factory(board=board, project=".", queue=QUEUE, lanes=1,
                    pipeline=[fake("build", build)],
                    triggers=[{"lane": "Backlog"}])
    board.add({"id": "F1", "title": "Filed by the fleet", "list": "Backlog",
               "status": "Backlog", "labels": []})
    report = plant.once()
    assert walked == ["F1"]
    assert report["tickets"] == {"F1": "done"}


def test_lane_trigger_refires_when_a_ticket_moves_back_into_the_lane():
    # Arrival and move-into are one mechanism: leaving the lane clears the
    # stamp, so a return fires the proc again.
    board = MemoryBoard()
    walked = []

    def build(work):
        walked.append(work.get("id"))
        return {"exit": "complete"}

    plant = factory(board=board, project=".", queue=QUEUE, lanes=1,
                    pipeline=[fake("build", build)],
                    triggers=[{"lane": "QA"}])
    board.add({"id": "F1", "title": "x", "list": "QA", "status": "QA", "labels": []})
    plant.once()
    assert walked == ["F1"]
    board.move("F1", state="queued", to_list="Queued")
    plant.once()
    assert board.get("F1").get("triggered") is None  # the stamp cleared on leaving
    board.move("F1", state="queued", to_list="QA")
    plant.once()
    assert walked == ["F1", "F1"]  # moving back in fired it again


def test_station_docstring_is_the_extra_instruction(tmp_path):
    model = ScriptedModel(
        Reply(text="", tool_calls=[ToolCall(id="c1", name="complete", arguments={"summary": "ok"})])
    )
    source = (
        "from circuitflow import station\n\n"
        "@station(role='validate', model=MODEL)\n"
        "def validate(work: dict) -> dict:\n"
        "    'Always run the fast suite first.'\n"
    )
    namespace = {"__name__": "flow_module", "__file__": str(tmp_path / "flow.py"), "MODEL": model}
    exec(source, namespace)
    validate = namespace["validate"]
    assert validate.instructions == "Always run the fast suite first."
    assert validate.spec()["role"] == "validate"
    result = validate({"id": "T1"})
    assert result["exit"] == "complete"
    sent = str(model.calls[0]["messages"])
    assert "Always run the fast suite first." in sent


def test_station_rejects_an_unknown_exit_early():
    with pytest.raises(Exception):
        station(role="build", exits=["explode"])(lambda work: {})


# -- shortform: claim, walk, gate, then, report ------------------------------

def test_once_walks_the_pipeline_to_done_through_the_gate():
    board = MemoryBoard([ticket()])
    order = []

    def plan(work):
        order.append("plan")
        return {"exit": "complete", "summary": "planned"}

    def build(work):
        order.append("build")
        assert work["title"] == "Ticket T1"
        return {"exit": "complete", "summary": "built"}

    plant = factory(board=board, project=".", queue=QUEUE, lanes=1,
                    pipeline=[fake("plan", plan), fake("build", build)],
                    gate="human", gate_handler=approve)
    report = plant.once()
    assert order == ["plan", "build"]
    assert report["tickets"] == {"T1": "done"}
    parked = board.get("T1")
    assert parked["state"] == "done"
    assert [e["event"] for e in parked["trail"]] == ["claimed", "gate-park", "gate-dispose"]
    assert board.reports()[0]["tickets"] == {"T1": "done"}


def test_then_steps_run_once_per_pass_after_the_gate():
    board = MemoryBoard([ticket("T1"), ticket("T2")])
    integrated = []

    def build(work):
        return {"exit": "complete", "summary": "built"}

    def integrate(work):
        integrated.append([t["id"] for t in work["tickets"]])
        return {"exit": "complete", "summary": "landed"}

    plant = factory(board=board, project=".", queue=QUEUE, lanes=2,
                    pipeline=[fake("build", build)], then=[fake("integrate", integrate)],
                    gate="human", gate_handler=approve)
    report = plant.once()
    assert integrated == [["T1", "T2"]]
    assert report["then"] == [{"station": "integrate", "exit": "complete", "summary": "landed"}]


def test_loopback_reruns_the_target_with_the_findings():
    board = MemoryBoard([ticket()])
    builds, validations = [], []

    def build(work):
        builds.append(dict(work))
        return {"exit": "complete", "summary": "built %d" % len(builds)}

    def validate(work):
        validations.append(dict(work))
        if len(validations) == 1:
            return {"exit": "send_back", "findings": "the flux capacitor is uncalibrated"}
        return {"exit": "complete", "summary": "valid"}

    plant = factory(board=board, project=".", queue=QUEUE, lanes=1,
                    pipeline=[fake("build", build), fake("validate", validate)],
                    loopbacks={"validate": "build"},
                    gate="human", gate_handler=approve)
    plant.once()
    assert len(builds) == 2
    assert builds[1]["findings"] == "the flux capacitor is uncalibrated"
    assert board.get("T1")["state"] == "done"


def test_loopback_exhaustion_sends_the_ticket_to_triage(tmp_path):
    board = MemoryBoard([ticket()])
    calls = {"build": 0}

    def build(work):
        calls["build"] += 1
        return {"exit": "complete", "summary": "built"}

    def validate(work):
        return {"exit": "send_back", "findings": "still wrong"}

    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("build", build), fake("validate", validate)],
                    loopbacks={"validate": "build"}, loopback_retries=2,
                    gate="human", gate_handler=approve)
    plant.once()
    assert board.get("T1")["state"] == "triage"
    assert calls["build"] == 3  # initial + 2 loop-backs, third send_back exhausts


def test_give_up_goes_to_triage_with_the_reason_on_the_trail():
    board = MemoryBoard([ticket()])

    def build(work):
        return {"exit": "give_up", "reason": "the repo has no tests to satisfy"}

    plant = factory(board=board, project=".", queue=QUEUE, lanes=1,
                    pipeline=[fake("build", build)])
    plant.once()
    parked = board.get("T1")
    assert parked["state"] == "triage"
    assert "no tests" in parked["trail"][-1]["reason"]


def test_error_exit_files_to_triage_with_the_message_verbatim(tmp_path):
    board = MemoryBoard([ticket()])

    def build(work):
        return {"exit": "error", "message": "provider refused the request (403)"}

    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("build", build)])
    plant.once()
    assert board.get("T1")["state"] == "triage"
    assert "403" in board.get("T1")["trail"][-1]["reason"]
    # Factory defaults match the conceptual doc: 60 steps / 60 minutes.
    assert plant._effective_max_steps() == 60
    assert plant._effective_max_duration() == 60.0


def test_provider_outage_rides_the_connection_cycle_not_triage(tmp_path):
    from circuitflow.models.base import ProviderDown

    board = MemoryBoard([ticket("T1")])
    calls = {"n": 0}
    seen_issue = []

    def build(work):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ProviderDown("connection refused (provider down)")
        seen_issue.append((board.get("T1") or {}).get("connection_issue"))
        return {"exit": "complete", "summary": "recovered"}

    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("build", build)], fallback_model="fallback-binding")
    plant._sleep = lambda _s: None
    plant._conn_backoff_start = 0.01
    plant.once()
    assert calls["n"] == 2
    assert seen_issue and seen_issue[0] is not None  # marked while riding the cycle
    assert board.get("T1")["state"] == "done"
    assert board.get("T1").get("connection_issue") is None  # cleared on recovery


def test_model_quirk_retries_once_then_triages(tmp_path):
    from circuitflow.models.base import ModelReplyError

    board = MemoryBoard([ticket("T1")])
    calls = {"n": 0}

    def build(work):
        calls["n"] += 1
        raise ModelReplyError("no exit op in reply")

    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("build", build)], fallback_model="fallback-binding")
    plant._sleep = lambda _s: None
    plant.once()
    assert calls["n"] == 2  # one retry, then terminal
    assert board.get("T1")["state"] == "triage"


def test_worktree_opens_only_at_build_not_for_research(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.t"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, check=True)
    (tmp_path / "a.txt").write_text("a")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp_path, check=True)

    board = MemoryBoard([ticket("T1")])
    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1, worktrees=True,
                    pipeline=[fake("plan", complete("researched"))])
    plant.once()
    assert board.get("T1")["state"] == "done"
    assert not board.get("T1").get("worktree")  # research needed no tree


def test_manager_plan_is_validated_before_anything_runs():
    board = MemoryBoard([ticket()])

    @manager
    def schedule(ready):
        return ["NOT-ON-THE-BOARD"]

    plant = factory(board=board, project=".", queue=QUEUE, lanes=1, manager=schedule,
                    pipeline=[fake("build", complete())])
    with pytest.raises(ValueError, match="unready ticket"):
        plant.once()
    assert board.get("T1")["state"] == "queued"


def test_default_manager_waits_for_dependencies():
    board = MemoryBoard([ticket("T2", depends_on=["T1"]), ticket("T1")])
    plant = factory(board=board, project=".", queue=QUEUE, lanes=1,
                    pipeline=[fake("build", complete())])
    plant.once()  # one batch: T1 (T2's dependency) — FIFO order is T2 first in the dict
    states = {t["id"]: t["state"] for t in board.list()}
    assert states["T1"] == "done"
    assert states["T2"] == "queued"
    plant.once()
    assert board.get("T2")["state"] == "done"


# -- serve(): the plant keeps claiming while a pass waits at the gate ---------

def test_serve_claims_new_tickets_while_a_pass_is_parked_at_the_gate():
    board = MemoryBoard([ticket("T1")])
    release = threading.Event()
    parked_at_handler = []

    def handler(tickets):
        parked_at_handler.extend(t["id"] for t in tickets)
        release.wait(timeout=15)
        return {t["id"]: "done" for t in tickets}

    plant = factory(board=board, project=".", queue=QUEUE, lanes=1,
                    pipeline=[fake("build", complete())],
                    gate="human", gate_handler=handler)
    stop = threading.Event()
    thread = threading.Thread(target=lambda: plant.serve(poll_interval=0.02, stop_event=stop), daemon=True)
    thread.start()
    try:
        assert wait_for(lambda: (board.get("T1") or {}).get("state") == "review")
        board.add(ticket("T2"))  # arrives while T1's pass is held at the gate
        assert wait_for(lambda: (board.get("T2") or {}).get("state") == "review")
        release.set()
        assert wait_for(lambda: board.get("T1")["state"] == "done" and board.get("T2")["state"] == "done")
    finally:
        release.set()
        stop.set()
        thread.join(timeout=10)
    assert sorted(parked_at_handler) == ["T1", "T2"]


# -- persistence + worktrees -----------------------------------------------------

def test_sqlite_board_survives_reopen_and_the_plant_uses_it(tmp_path):
    path = tmp_path / ".circuitflow" / "board.sqlite3"
    board = SqliteBoard(path, [ticket()])
    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("build", complete())],
                    gate="human", gate_handler=approve)
    plant.once()
    reopened = SqliteBoard(path)
    assert reopened.get("T1")["state"] == "done"
    assert reopened.reports()[0]["tickets"] == {"T1": "done"}


def test_worktree_lane_runs_in_a_tree_that_is_cleaned_up_afterwards(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.t"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, check=True)
    (tmp_path / "a.txt").write_text("a")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp_path, check=True)

    board = MemoryBoard([ticket("T9", title="A tiny change")])
    seen_projects = []

    def build(work):
        return {"exit": "complete", "summary": "built"}

    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    worktrees=True, pipeline=[fake("build", build)])
    # A plain callable cannot see its project; the worktree is asserted via
    # the board record + git itself below.
    plant.once()
    recorded = board.get("T9")
    assert recorded["state"] == "done"
    assert recorded["worktree"].startswith(str(tmp_path))
    branches = subprocess.run(["git", "branch", "--list", "factory/T9*"],
                              cwd=tmp_path, capture_output=True, text=True).stdout
    assert "factory/T9" in branches
    trees = subprocess.run(["git", "worktree", "list"], cwd=tmp_path,
                           capture_output=True, text=True).stdout
    assert recorded["worktree"] not in trees  # tree removed, branch kept


# -- longform ---------------------------------------------------------------------

def test_worktree_onboards_untracked_entries_as_symlinks_by_default(tmp_path):
    from pathlib import Path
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

    board = MemoryBoard([ticket("T1")])
    wt_path = tmp_path / ".circuitflow" / "worktrees" / "T1"
    seen = {}

    def build(work):
        seen.update({
            "node_modules": (wt_path / "node_modules").is_symlink(),
            "env": (wt_path / ".env").is_symlink(),
            "scratch": (wt_path / "scratch.txt").exists(),
        })
        (wt_path / "agent.txt").write_text("uncommitted agent work")
        return {"exit": "complete", "summary": "done"}

    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    worktrees=True, pipeline=[fake("build", build)])
    plant.once()
    wt = Path(board.get("T1")["worktree"])
    assert seen == {"node_modules": True, "env": True, "scratch": True}
    assert (wt / "node_modules" / "pkg.js").read_text() == "pkg"
    assert (wt / "node_modules").is_symlink()   # shared: no reinstall per iteration
    assert (wt / ".env").read_text() == "SECRET=1"
    assert (wt / ".env").is_symlink()
    assert (wt / "scratch.txt").exists()


def test_worktree_onboarding_can_opt_out_of_symlinks(tmp_path):
    from pathlib import Path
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

    board = MemoryBoard([ticket("T1")])
    wt_path = tmp_path / ".circuitflow" / "worktrees" / "T1"

    def build(work):
        (wt_path / "agent.txt").write_text("uncommitted agent work")
        return {"exit": "complete", "summary": "done"}

    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    worktrees=True, worktree_onboard="cow",
                    pipeline=[fake("build", build)])
    plant.once()
    wt = Path(board.get("T1")["worktree"])
    assert (wt / "node_modules" / "pkg.js").read_text() == "pkg"
    assert not (wt / "node_modules").is_symlink()  # real files for bundlers that reject symlinks
    assert (wt / ".env").read_text() == "SECRET=1"
    assert not (wt / ".env").is_symlink()


def test_longform_lane_subflow_with_the_stations_proxy():
    board = MemoryBoard([ticket()])
    order = []

    def build(work):
        order.append("build")
        return {"exit": "complete", "summary": "built"}

    def validate(work):
        order.append("validate")
        return {"exit": "complete", "passed": True, "summary": "valid"}

    @factory(board=board, project=".", queue=QUEUE, lanes=1, gate="human",
             gate_handler=approve, stations=[fake("build", build), fake("validate", validate)])
    def release(ticket, stations):
        built = stations.build(ticket)
        verdict = stations.validate(built)
        assert verdict["passed"]
        return {"exit": "complete", "summary": "shipped"}

    assert release.name == "release"
    report = release.once()
    assert order == ["build", "validate"]
    assert report["tickets"] == {"T1": "done"}


def test_longform_worktree_carries_through_to_later_stations(tmp_path):
    """A longform lane opens the tree at Build and every later station runs
    in that same tree and sees its path (docs/factory.md: runtime owns
    worktrees in longform too)."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.t"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, check=True)
    (tmp_path / "a.txt").write_text("a")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp_path, check=True)
    root = tmp_path.resolve()

    seen = {}

    def build(work, project=None):
        seen["build_project"] = Path(project)
        (Path(project) / "made-by-build.txt").write_text("built")
        return {"exit": "complete", "summary": "built"}

    def validate(work, project=None):
        seen["validate_project"] = Path(project)
        seen["validate_worktree"] = work.get("worktree")
        seen["file_visible"] = (Path(project) / "made-by-build.txt").is_file()
        return {"exit": "complete", "summary": "valid"}

    board = MemoryBoard([ticket("T1", title="A tiny change")])

    @factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1, worktrees=True,
             gate="human", gate_handler=approve, stations=[build, validate])
    def release(ticket, stations):
        built = stations.build(ticket)
        stations.validate(built)
        return {"exit": "complete", "summary": "shipped"}

    report = release.once()
    assert report["tickets"] == {"T1": "done"}
    assert seen["build_project"] != root
    assert seen["build_project"] == seen["validate_project"]  # same tree, not the main checkout
    assert Path(seen["validate_worktree"]) == seen["validate_project"]
    assert seen["file_visible"]  # validate saw what build wrote in the tree


def test_plain_callable_station_receives_project_and_drives_the_loopback(tmp_path):
    """A plain function is a deterministic station: it gets the lane's
    project when it accepts `project=` and its send_back loops to Build."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.t"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, check=True)
    (tmp_path / "a.txt").write_text("a")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp_path, check=True)
    root = tmp_path.resolve()

    rounds = {"build": 0, "validate": 0}
    projects = []
    findings_seen = []

    def build(work, project=None):
        rounds["build"] += 1
        if rounds["build"] > 1:
            findings_seen.append(work.get("findings"))
        (Path(project) / "marker.txt").write_text(str(rounds["build"]))
        return {"exit": "complete", "summary": "built %d" % rounds["build"]}

    def validate(work, project=None):
        rounds["validate"] += 1
        projects.append(Path(project))
        assert (Path(project) / "marker.txt").is_file()
        assert Path(work["worktree"]) == Path(project)
        if rounds["validate"] == 1:
            return {"exit": "send_back", "findings": "marker says 1, want 2"}
        return {"exit": "complete", "summary": "valid"}

    board = MemoryBoard([ticket("T1", title="A tiny change")])
    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1, worktrees=True,
                    pipeline=[build, validate], loopbacks={"validate": "build"},
                    loopback_retries=3, gate="human", gate_handler=approve)
    report = plant.once()

    assert report["tickets"] == {"T1": "done"}
    assert rounds == {"build": 2, "validate": 2}
    assert all(p != root for p in projects)
    assert projects[0] == projects[1]
    assert findings_seen == ["marker says 1, want 2"]  # the oracle's findings reached Build


def test_longform_stations_global_proxy_needs_a_lane():
    from circuitflow import stations
    with pytest.raises(RuntimeError, match="only available inside a factory lane"):
        stations.build({})


def test_longform_body_trail_survives_to_the_board(tmp_path):
    """A body that threads its own per-station trail (generated
    longform/LangGraph `_merge`) keeps it on the envelope the then-steps
    receive — the lane entry rides on top instead of replacing it."""
    board = MemoryBoard([ticket()])
    seen = {}

    def build(work):
        return {"exit": "complete", "summary": "built"}

    def integrate(work):
        seen["trail"] = list((work.get("results") or {}).get("T1", {}).get("trail") or [])
        return {"exit": "complete"}

    @factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1, gate="human",
             gate_handler=approve, stations=[fake("build", build)],
             then=[fake("integrate", integrate)])
    def release(ticket, stations):
        work = stations.build(ticket)
        work["trail"] = list(work.get("trail") or []) + [
            {"station": "build", "exit": "complete", "summary": "built"}]
        return work

    release.once()
    trail = [e for e in seen["trail"] if isinstance(e, dict)]
    assert any(e.get("station") == "build" for e in trail)
    assert trail[-1]["station"] == "release"  # the lane's own entry rides on top


def test_merge_station_result_threads_envelope_artifacts_and_plan():
    from circuitflow import merge_station_result

    work = {"id": "T1", "title": "Task", "trail": []}
    planned = merge_station_result(
        work, {"exit": "complete", "summary": "planned", "steps": 4,
               "for_build": {"steps": ["a"]}, "for_check": {"rows": ["b"]}}, "plan")
    assert planned["id"] == "T1" and planned["title"] == "Task"  # envelope survives
    assert "steps" not in planned  # reserved session keys never merge
    assert planned["artifacts"]["plan"]["status"] == "complete"
    assert planned["plan_for_build"] == {"steps": ["a"]}
    assert planned["plan_for_check"] == {"rows": ["b"]}

    built = merge_station_result(planned, {"exit": "send_back", "findings": "nope"}, "validate")
    assert built["findings"] == "nope"
    assert built["artifacts"]["plan"]["summary"] == "planned"  # prior artifacts kept
    assert built["artifacts"]["validate"]["status"] == "send_back"
    assert [e["station"] for e in built["trail"]] == ["plan", "validate"]


# -- the served board ---------------------------------------------------------

def _get(url, opener=None):
    import urllib.request
    if opener is not None:
        return opener.open(url, timeout=5)
    return urllib.request.urlopen(url, timeout=5)


def _start_served_plant(board, tmp_path, **serve_kwargs):
    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("build", complete())], gate="human")
    stop = threading.Event()
    kwargs = {"poll_interval": 0.02, "stop_event": stop, "port": 0}
    kwargs.update(serve_kwargs)
    thread = threading.Thread(target=lambda: plant.serve(**kwargs), daemon=True)
    thread.start()
    assert wait_for(lambda: plant.board_url is not None)
    return plant, stop, thread


def test_served_board_shows_the_board_and_approves_the_gate(tmp_path):
    board = MemoryBoard([ticket("T1", title="Widget sprocket")])
    plant, stop, thread = _start_served_plant(board, tmp_path, board_ui=True)
    try:
        assert wait_for(lambda: board.get("T1")["state"] == "review")
        with _get(plant.board_url) as response:
            page = response.read().decode()
        assert "Widget sprocket" in page
        assert "Review" in page and "Approved" in page and "In Progress" in page
        # Approve the gate over HTTP: the held pass drains.
        import urllib.request
        request = urllib.request.Request(plant.board_url + "/gate/T1/approve", data=b"", method="POST")
        with _get(request) as response:
            assert response.status == 200
        assert wait_for(lambda: board.get("T1")["state"] == "done")
        with _get(plant.board_url + "/?selected=T1&tab=trace") as response:
            detail = response.read().decode()
        assert "gate-park" in detail  # trace tab carries the full trail, gate park included
    finally:
        stop.set()
        thread.join(timeout=10)


def test_served_board_phone_full_view_panels_and_move_submenu(tmp_path):
    # Phone (2026-12-13): preview + config fill the screen under 600px, and
    # the card menu's Move submenu offers the other lanes, moving the ticket
    # and scrolling the target lane into view across the reload.
    board = MemoryBoard([ticket("T1", title="Widget sprocket")])
    plant, stop, thread = _start_served_plant(board, tmp_path, board_ui=True)
    try:
        with _get(plant.board_url) as response:
            page = response.read().decode()
        # without the viewport meta a real phone lays out at ~980px and the
        # media query below never fires — the meta is half the feature.
        assert "<meta name='viewport' content='width=device-width, initial-scale=1'>" in page
        assert "@media (max-width:600px)" in page
        assert "#preview{position:fixed;inset:0" in page
        assert "#configPanel{width:100%" in page
        # the Move submenu: other lanes only (the current column is filtered
        # out client-side), and the landing lane is stashed for the reload.
        assert "cf-scroll-lane" in page
        assert ".filter(el=>el.dataset.state&&el.dataset.state!==colState)" in page
        assert "scrollIntoView({behavior:'smooth',inline:'start',block:'nearest'})" in page
        # the preview's close ✕ exists (the phone's way back from full-view)
        with _get(plant.board_url + "/?selected=T1") as response:
            detail = response.read().decode()
        assert "title='Close'>✕</a>" in detail
    finally:
        stop.set()
        thread.join(timeout=10)


def test_served_board_login_password_set_in_code(tmp_path):
    import http.cookiejar
    import urllib.error
    import urllib.parse
    import urllib.request

    board = MemoryBoard([ticket("T1")])
    plant, stop, thread = _start_served_plant(board, tmp_path, board_ui=True, password="sprocket-pw")
    try:
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        with opener.open(plant.board_url, timeout=5) as response:  # redirected to /login
            assert "/login" in response.geturl()
            login_page = response.read().decode()
            assert "Password" in login_page
            # A real visible username field + current-password autocomplete:
            # browsers only offer to save when both fields are present.
            assert "autocomplete='username'" in login_page
            assert "value='operator'" in login_page
            assert "autocomplete='current-password'" in login_page
        wrong = urllib.request.Request(
            plant.board_url + "/login",
            data=urllib.parse.urlencode({"password": "nope"}).encode(), method="POST")
        with pytest.raises(urllib.error.HTTPError) as caught:
            opener.open(wrong, timeout=5)
        assert caught.value.code == 401
        right = urllib.request.Request(
            plant.board_url + "/login",
            data=urllib.parse.urlencode({"password": "sprocket-pw", "remember": "1"}).encode(), method="POST")
        with opener.open(right, timeout=5) as response:
            assert response.status == 200
        session_cookies = [c for c in jar if c.name == "board_session"]
        assert session_cookies and session_cookies[0].expires > time.time() + 2_000_000  # ~30 days, persistent
        with opener.open(plant.board_url, timeout=5) as response:
            page = response.read().decode()
            assert "CircuitFlow" in page and "wordmark" in page
    finally:
        stop.set()
        thread.join(timeout=10)


def test_served_board_viewer_role_is_read_only(tmp_path):
    import http.cookiejar
    import urllib.error
    import urllib.parse
    import urllib.request

    board = MemoryBoard([ticket("T1")])
    users = {"alice": ("alice-pw", "operator"), "bob": ("bob-pw", "viewer")}
    plant, stop, thread = _start_served_plant(board, tmp_path, board_ui=True, users=users)
    try:
        def login(username, password):
            jar = http.cookiejar.CookieJar()
            opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
            req = urllib.request.Request(
                plant.board_url + "/login",
                data=urllib.parse.urlencode(
                    {"username": username, "password": password}).encode(),
                method="POST")
            with opener.open(req, timeout=5) as response:
                assert response.status == 200
            return opener

        viewer = login("bob", "bob-pw")
        with viewer.open(plant.board_url, timeout=5) as response:  # reading is fine
            assert response.status == 200
        def write_request():
            # Fresh Request per opener: urllib mutates headers (Cookie) in place.
            return urllib.request.Request(
                plant.board_url + "/api/prefs",
                data=urllib.parse.urlencode({"collapsed": "Specs"}).encode(), method="POST")

        with pytest.raises(urllib.error.HTTPError) as caught:
            viewer.open(write_request(), timeout=5)
        assert caught.value.code == 403

        operator = login("alice", "alice-pw")
        with operator.open(write_request(), timeout=5) as response:
            assert response.status == 200

        with pytest.raises(urllib.error.HTTPError) as caught:  # wrong password for a known user
            login("bob", "not-bobs")
        assert caught.value.code in (401, 403)
    finally:
        stop.set()
        thread.join(timeout=10)


def test_served_board_trail_records_the_logged_in_user(tmp_path):
    # The audit: human trail rows name WHO. Two operators; each of their
    # actions carries its own name — a gate disposition and a note.
    import http.cookiejar
    import urllib.parse
    import urllib.request

    board = MemoryBoard([ticket("T1")])
    users = {"alice": ("alice-pw", "operator"), "bob": ("bob-pw", "operator")}
    plant, stop, thread = _start_served_plant(board, tmp_path, board_ui=True, users=users)
    try:
        assert wait_for(lambda: board.get("T1")["state"] == "review")

        def login(username, password):
            jar = http.cookiejar.CookieJar()
            opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
            data = urllib.parse.urlencode({"username": username, "password": password}).encode()
            opener.open(urllib.request.Request(plant.board_url + "/login", data=data), timeout=5)
            return opener

        alice = login("alice", "alice-pw")
        approve = urllib.request.Request(plant.board_url + "/gate/T1/approve", data=b"", method="POST")
        with alice.open(approve, timeout=5) as response:
            assert response.status == 200
        assert wait_for(lambda: board.get("T1")["state"] == "done")
        dispose = [r for r in board.get("T1")["trail"]
                   if isinstance(r, dict) and r.get("event") == "gate-dispose"]
        assert dispose and dispose[-1].get("actor") == "alice"

        bob = login("bob", "bob-pw")
        note = urllib.request.Request(plant.board_url + "/tickets/T1/comment",
                                      data=urllib.parse.urlencode({"text": "from bob"}).encode(),
                                      method="POST")
        with bob.open(note, timeout=5) as response:
            assert response.status == 200
        notes = [r for r in board.get("T1")["trail"]
                 if isinstance(r, dict) and r.get("event") == "note"]
        assert notes and notes[-1].get("actor") == "bob"
    finally:
        stop.set()
        thread.join(timeout=10)


def test_served_board_config_panel_defines_lanes(tmp_path):
    # The board's setup is where the pipeline is defined: the Lanes section
    # lists the defined (custom) lanes, adds by form (no prompt()) and
    # removes by form.
    import urllib.parse
    board = MemoryBoard()
    plant, stop, thread = _start_served_plant(board, tmp_path, board_ui=True)
    try:
        with _get(plant.board_url + "/config") as response:
            page = response.read().decode()
        assert "<h2>Lanes</h2>" in page
        assert "System lanes: Specs · Backlog" in page
        _post(plant.board_url + "/lists",
              data=urllib.parse.urlencode({"name": "Design review"}).encode())
        with _get(plant.board_url + "/config") as response:
            page = response.read().decode()
        assert "Design review ✕" in page
        _post(plant.board_url + "/lists",
              data=urllib.parse.urlencode({"remove": "Design review"}).encode())
        with _get(plant.board_url + "/config") as response:
            page = response.read().decode()
        assert "Design review ✕" not in page
    finally:
        stop.set()
        thread.join(timeout=10)


def test_served_board_config_panel_saves_renames_and_connects_provider_lanes(tmp_path):
    import json
    import urllib.parse
    import urllib.request

    board = MemoryBoard([ticket("T1")])
    plant, stop, thread = _start_served_plant(board, tmp_path, board_ui=True)
    try:
        assert wait_for(lambda: board.get("T1")["state"] == "review")
        with _get(plant.board_url + "/config") as response:
            page = response.read().decode()
            assert "Factory config" in page
            assert "name='worktreeOnboard'" in page
        form = urllib.parse.urlencode({
            "laneName-review": "Human review",
            "loopbackRetries": "5",
            "worktreeOnboard": "cow",
            "github-enabled": "1", "github-repo": "acme/widgets",
            "jira-enabled": "1", "jira-site": "acme.atlassian.net", "jira-project": "OPS",
        }).encode()
        request = urllib.request.Request(plant.board_url + "/config", data=form, method="POST")
        with _get(request) as response:
            assert "Saved" in response.read().decode()
        saved = json.loads((tmp_path / ".circuitflow" / "config.json").read_text())
        assert saved["loopbackRetries"] == 5
        assert saved["worktreeOnboard"] == "cow"
        assert plant._worktree_onboard() == "cow"
        assert saved["laneNames"]["review"] == "Human review"
        assert saved["integrations"]["github"]["enabled"] is True
        with _get(plant.board_url) as response:
            page = response.read().decode()
        assert "Human review" in page
        assert "GitHub Issues" in page and "Jira" in page
        assert "mirroring adapter is a pending slice" not in page  # no helper text in provider lanes
        assert "src='/jira.png'" in page  # the real Jira mark, not a glyph
        assert "draggable" in page  # cards drag between lanes
        assert "class='lane-add'" in page  # bottom-of-lane add buttons
        # Adding through a provider lane lands a mirror entry there.
        _post(plant.board_url + "/tickets",
              data=urllib.parse.urlencode({"title": "New jira thing", "target": "jira"}).encode())
        assert any(t["title"] == "New jira thing" and t["list"] == "jira" for t in board.list())
    finally:
        stop.set()
        thread.join(timeout=10)


def test_board_server_move_semantics():
    from circuitflow.board_server import BoardServer

    board = MemoryBoard([ticket("T1"), ticket("T2")])
    server = BoardServer(board)
    server.move("T1", "in-flight")
    assert board.get("T1")["state"] == "in-flight"
    server.move("T1", "review")
    server.move("T1", "done")
    assert board.get("T1")["state"] == "done"
    assert board.get("T1")["trail"][-1]["event"] == "gate-dispose"
    server.move("T1", "queued")  # a human drag back to Queued is a fresh run
    assert board.get("T1")["state"] == "queued"
    server.move("T2", "triage")
    assert board.get("T2")["state"] == "triage"


def test_loopback_bound_can_come_from_the_board_config(tmp_path):
    import json

    (tmp_path / ".circuitflow").mkdir(parents=True)
    (tmp_path / ".circuitflow" / "config.json").write_text(json.dumps({"loopbackRetries": 1}))
    board = MemoryBoard([ticket()])
    calls = {"build": 0}

    def build(work):
        calls["build"] += 1
        return {"exit": "complete", "summary": "built"}

    def validate(work):
        return {"exit": "send_back", "findings": "still wrong"}

    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("build", build), fake("validate", validate)],
                    loopbacks={"validate": "build"}, loopback_retries=9)
    plant.once()
    assert calls["build"] == 2  # initial + the one configured loop-back (panel overrides code)
    assert board.get("T1")["state"] == "triage"


def _post(url, data=None, json_body=None):
    import urllib.request
    if json_body is not None:
        request = urllib.request.Request(
            url, data=json.dumps(json_body).encode(), method="POST",
            headers={"Content-Type": "application/json"})
    else:
        request = urllib.request.Request(url, data=data or b"", method="POST")
    with _get(request) as response:
        return response.status, response.read().decode()


def test_served_board_columns_collapse_reorder_composer_and_gear(tmp_path):
    board = MemoryBoard([
        ticket("T1"),
        ticket("S1", title="A spec brief", kind="spec", list="specs"),
        ticket("B1", title="Someday maybe", list="Backlog"),
    ])
    plant, stop, thread = _start_served_plant(board, tmp_path, board_ui=True)
    try:
        assert wait_for(lambda: board.get("T1")["state"] == "review")
        assert board.get("B1")["state"] == "queued"  # shelf stock is never claimed
        with _get(plant.board_url) as response:
            page = response.read().decode()
        for lane in ("Specs", "Backlog", "Triage", "Queued", "In Progress", "Review", "Approved", "Shipped"):
            assert lane in page
        assert "id='gearbtn'" in page and "id='configPanel'" in page
        assert "Factory config" in page
        # Every getElementById in the page script must resolve, or the
        # handlers after it (gear, search, drag) silently never register.
        import re
        # Ids accessed with ?. are preview-only and may be absent on the bare board.
        referenced = set(re.findall(r"getElementById\('([^']+)'\)(?!\?)", page))
        referenced -= {"notesView", "notesEdit", "noteseditbtn", "pvlayout"}  # preview-only, guarded by ?./existence
        present = set(re.findall(r"id='([^']+)'", page))
        assert referenced <= present, referenced - present
        assert "New ticket" in page
        # Collapse the Queued lane -> shelf strip.
        _post(plant.board_url + "/api/prefs", json_body={"collapsed": ["queued"]})
        with _get(plant.board_url) as response:
            script = response.read().decode()
        # The shelf carries data-state; its click handler must read that key
        # (regression: it read dataset.key and never reopened).
        assert "querySelectorAll('.shelf')" in script and "s.dataset.state" in script
        with _get(plant.board_url) as response:
            shelf_page = response.read().decode()
        # Queued is the default composer target, so its strip carries the
        # selected-lane class (tap semantics: tap selects, tap again expands).
        import re as _re
        assert _re.search(r"class='shelf[^']*' data-state='queued'", shelf_page)
        # Rearrange: Approved first.
        _post(plant.board_url + "/api/prefs", json_body={
            "order": ["done", "review", "in-flight", "queued", "triage",
                      "custom:Backlog", "specs", "shipped"]})
        with _get(plant.board_url) as response:
            page = response.read().decode()
        body = page[page.index("<body>"):]
        assert body.index("data-state='done'") < body.index("data-state='specs'")
        # Composer creates a ticket in the targeted lane.
        import urllib.parse
        _post(plant.board_url + "/tickets",
              data=urllib.parse.urlencode({"title": "Composed thing", "target": "queued"}).encode())
        assert any(t["title"] == "Composed thing" for t in board.list())
        # Long text splits: first line is the title, the rest is the notes.
        _post(plant.board_url + "/tickets",
              data=urllib.parse.urlencode({"title": "Long ticket\nthe description body", "target": "queued"}).encode())
        long_ticket = next(t for t in board.list() if t["title"] == "Long ticket")
        assert long_ticket["notes"] == "the description body"
    finally:
        stop.set()
        thread.join(timeout=10)


def test_served_board_list_mode_theme_and_lane_tap(tmp_path):
    # The header display switch (Board ⇄ List), the theme toggle (dark /
    # light persisted), the tap-selects-then-toggles lane contract,
    # and the touch long-press drag — Circuitry parity, both themes.
    board = MemoryBoard([
        ticket("T1", title="Widget sprocket"),
        ticket("T2", title="Second widget", list="Backlog"),
    ])
    plant, stop, thread = _start_served_plant(board, tmp_path, board_ui=True)
    try:
        with _get(plant.board_url) as response:
            page = response.read().decode()
        # Header switch + theme toggle exist; kanban is the default mode.
        assert "id='mode-kanban'" in page and "id='mode-list'" in page
        assert "id='themebtn'" in page
        # Two states only: dark is the default; no auto/OS following.
        assert "data-theme='dark'" in page
        assert "html.light" in page and "prefers-color-scheme: dark" in page
        assert "id='board'" in page and "list-mode" in page  # CSS present
        # No explicit pick yet: the phone layout defaults to list client-side.
        assert "const DISPLAY_MODE_EXPLICIT=false" in page
        assert "max-width: 600px" in page and "classList.add('list-mode')" in page
        # Tap contract in the script: header tap on the selected lane toggles,
        # shelf tap on the selected lane expands, otherwise it selects.
        assert "e.target.closest('h2')&&col.classList.contains('target')" in page
        assert "s.classList.contains('target')" in page
        # Long-press touch drag: armed on touch pointers only, ghost follows,
        # release commits through moveTicket; mouse keeps native dragstart.
        assert "e.pointerType!=='touch'" in page
        assert "touch-ghost" in page and "drag-armed" in page
        assert "suppressClickUntil" in page
        # Switch to list mode: lanes render as stacked folders, tickets
        # indented under them (same DOM, list-mode CSS on the container).
        _post(plant.board_url + "/api/prefs", json_body={"displayMode": "list"})
        with _get(plant.board_url) as response:
            list_page = response.read().decode()
        assert "<div id='board' class='list-mode'>" in list_page
        assert "const DISPLAY_MODE_EXPLICIT=true" in list_page  # the pick now persists
        assert "#board.list-mode .col .cards" in list_page
        assert "aria-pressed='true' title='List" in list_page or "mode-btn on" in list_page
        # A collapsed lane in list mode is a header-only folder (drop target),
        # not a vertical shelf strip.
        _post(plant.board_url + "/api/prefs", json_body={"collapsed": ["queued"]})
        with _get(plant.board_url) as response:
            collapsed_page = response.read().decode()
        assert "col collapsed-hdr" in collapsed_page
        assert "data-state='queued'" in collapsed_page
        # Theme persists and lands on the html tag.
        _post(plant.board_url + "/api/prefs", json_body={"theme": "light"})
        with _get(plant.board_url) as response:
            themed = response.read().decode()
        assert "data-theme='light'" in themed
        assert "classList.add('light')" in themed
        # Invalid prefs values are dropped, never stored.
        _post(plant.board_url + "/api/prefs", json_body={"displayMode": "bogus", "theme": "neon"})
        with _get(plant.board_url) as response:
            after = response.read().decode()
        assert "data-theme='light'" in after and "class='list-mode'" in after
    finally:
        stop.set()
        thread.join(timeout=10)


def test_move_to_column_promotes_a_mirror_issue():
    from circuitflow.board_server import BoardServer

    board = MemoryBoard([
        {"id": "GH7", "title": "From GitHub", "list": "github", "state": "queued",
         "issue": {"provider": "github", "number": 7, "repo": "acme/widgets"}},
    ])
    server = BoardServer(board)
    server.move_to_column("GH7", "queued")
    taken = board.get("GH7-taken")
    assert taken is not None and taken["list"] == "queued" and taken["state"] == "queued"
    assert board.get("GH7")["state"] == "queued"  # the mirror entry stays


def test_served_board_empty_states_match_circuitry(tmp_path):
    board = MemoryBoard()
    plant, stop, thread = _start_served_plant(board, tmp_path, board_ui=True)
    try:
        with _get(plant.board_url) as response:
            page = response.read().decode()
        assert "Nothing here yet" in page    # system lanes (Specs, Triage, ...)
        assert "Drop tickets here" in page   # custom lists (Backlog)
        # Lanes hug their content height (owner reversal of the old
        # full-height stretch): an empty lane is header + empty line, still
        # a drop target via the whole section; a full lane caps at the board
        # height and its cards scroll. Specs' + is permanent, others on hover.
        assert "#board{display:flex;overflow-x:auto;flex:1;min-width:0;padding:.5rem;align-items:flex-start}" in page
        assert "max-height:calc(100% - 2.75rem)" in page
        assert ".lane-addwrap{position:absolute;left:0;right:0;top:calc(100% + 4px)" in page  # + floats UNDER the lane
        assert ".col[data-state='specs'] .lane-add{opacity:1}" in page
        # Collapse chevron sits FIRST in the lane header, before the name.
        body = page[page.index("<body>"):]
        assert body.index("collapse-btn") < body.index("lane-name")
        assert "title='Collapse column'>‹</button>" in body
        # A lane is selected by clicking it (whole column, persisted):
        # Queued is the default target, and the choice survives a reload.
        assert "target' data-state='queued'" in body
        _post(plant.board_url + "/api/prefs", json_body={"target": "specs"})
        with _get(plant.board_url) as response:
            assert "target' data-state='specs'" in response.read().decode()
    finally:
        stop.set()
        thread.join(timeout=10)


def test_served_board_identity_logo_and_board_name(tmp_path):
    from circuitflow.board_server import BoardServer

    board = MemoryBoard([ticket("T1")])
    server = BoardServer(board, board_name="Release Factory")
    url = server.start("127.0.0.1", 0)
    try:
        with _get(url + "/logo.png") as response:
            assert response.headers.get_content_type() == "image/png"
            # Circuitry's actual logo-white.png, byte for byte.
            assert response.read().startswith(b"\x89PNG")
        with _get(url) as response:
            page = response.read().decode()
        assert "<title>Release Factory</title>" in page  # browser-tab identity
        assert "class='wordmark'>Release Factory</span>" in page
        assert "src='/logo.png'" in page
    finally:
        server.stop()
    # The factory declaration carries it too.
    plant = factory(board=board, project=".", queue=QUEUE, lanes=1,
                    pipeline=[fake("build", complete())], board_name="Release Factory")
    assert plant.describe()["board_name"] == "Release Factory"
    # Default identity is CircuitFlow.
    assert BoardServer(board).display_name() == "CircuitFlow"


def test_served_board_preview_panel_details_report_comment_and_update(tmp_path):
    import urllib.parse

    board = MemoryBoard([ticket(
        "T1", title="Preview me", notes="Goal\n- ship the sprocket\n\nContext line",
        trail=[{"station": "build", "exit": "complete", "summary": "built the thing", "at": 1700000000}])])
    plant, stop, thread = _start_served_plant(board, tmp_path, board_ui=True)
    try:
        assert wait_for(lambda: board.get("T1")["state"] == "review")
        # Default tab for a walked ticket is Report (Circuitry's rule).
        with _get(plant.board_url + "/?selected=T1") as response:
            page = response.read().decode()
        assert "built the thing" in page
        assert "Add a note for the next pass" in page
        # Details: editable title/notes, priority + lane selects, parsed notes.
        with _get(plant.board_url + "/?selected=T1&tab=details") as response:
            page = response.read().decode()
        assert "pv-notesec-label'>Goal" in page
        assert "no priority" in page and "P1 — urgent" in page
        # Update title + priority over HTTP.
        _post(plant.board_url + "/tickets/T1/update",
              data=urllib.parse.urlencode({"title": "Renamed sprocket", "priority": "1"}).encode())
        assert board.get("T1")["title"] == "Renamed sprocket"
        assert board.get("T1")["priority"] == 1
        # Comment lands as a note report row.
        _post(plant.board_url + "/tickets/T1/comment",
              data=urllib.parse.urlencode({"text": "looks good, ship it"}).encode())
        assert any(e.get("kind") == "note" for e in board.get("T1")["trail"])
        # Trace tab shows snapshots.
        with _get(plant.board_url + "/?selected=T1&tab=trace") as response:
            assert "snapshot" in response.read().decode()
        # A long unnamed commit lands title-less with its description.
        _post(plant.board_url + "/tickets",
              data=urllib.parse.urlencode({"title": "", "notes": "body only", "target": "queued"}).encode())
        unnamed = [t for t in board.list() if t.get("notes") == "body only"]
        assert unnamed and unnamed[0]["title"] == ""
    finally:
        stop.set()
        thread.join(timeout=10)


def test_served_board_lands_as_selector_on_specs(tmp_path):
    import urllib.parse

    board = MemoryBoard([ticket("S1", title="Epic sprocket", kind="spec", list="specs", lands_as="branch")])
    plant, stop, thread = _start_served_plant(board, tmp_path, board_ui=True)
    try:
        # The card carries the lands chip; the preview carries the selector
        # with the current value selected.
        with _get(plant.board_url) as response:
            page = response.read().decode()
        assert "chip lands" in page and ">branch</span>" in page
        with _get(plant.board_url + "/?selected=S1&tab=details") as response:
            page = response.read().decode()
        assert "name='lands_as'" in page
        assert "<option value='branch' selected>Branch</option>" in page
        # Changing it over HTTP lands on the record (validated values only).
        _post(plant.board_url + "/tickets/S1/update",
              data=urllib.parse.urlencode({"lands_as": "experimental"}).encode())
        assert board.get("S1")["lands_as"] == "experimental"
        _post(plant.board_url + "/tickets/S1/update",
              data=urllib.parse.urlencode({"lands_as": "bogus"}).encode())
        assert board.get("S1")["lands_as"] == "experimental"
        # The composer stamps it at creation for specs.
        _post(plant.board_url + "/tickets",
              data=urllib.parse.urlencode({"title": "New epic", "target": "specs",
                                           "kind": "spec", "lands_as": "shared"}).encode())
        created = [t for t in board.list() if t.get("title") == "New epic"]
        assert created and created[0]["lands_as"] == "shared"
    finally:
        stop.set()
        thread.join(timeout=10)


def test_served_board_pause_stops_claiming_but_board_stays_up(tmp_path):
    board = MemoryBoard([ticket("T1")])
    plant, stop, thread = _start_served_plant(board, tmp_path, board_ui=True)
    try:
        assert wait_for(lambda: board.get("T1")["state"] == "review")
        with _get(plant.board_url) as response:
            assert "■ Stop</button>" in response.read().decode()  # Circuitry's Run/Stop wording
        _post(plant.board_url + "/plant/pause")
        with _get(plant.board_url) as response:  # board still served, now offering Run
            page = response.read().decode()
        assert "▶ Run</button>" in page and "btn-run" in page
        board.add(ticket("T2"))
        time.sleep(0.4)
        assert board.get("T2")["state"] == "queued"  # paused: nothing claimed
        _post(plant.board_url + "/plant/play")
        assert wait_for(lambda: board.get("T2")["state"] == "review")
    finally:
        stop.set()
        thread.join(timeout=10)


def test_served_board_ticket_drag_reorders_within_and_across_lanes(tmp_path):
    import urllib.parse
    board = MemoryBoard([ticket("A"), ticket("B"), ticket("C")])
    plant, stop, thread = _start_served_plant(board, tmp_path, board_ui=True, start_paused=True)
    try:
        def card_order(page):
            return [page.index("data-id='%s'" % tid) for tid in "ABC"]

        def move(tid, to, before=None):
            form = {"id": tid, "to": to}
            if before is not None:
                form["before"] = before
            _post(plant.board_url + "/move", data=urllib.parse.urlencode(form).encode())

        with _get(plant.board_url) as response:
            initial = card_order(response.read().decode())
        assert initial == sorted(initial)  # insertion order before any drag
        move("C", "queued", "A")  # drag C to the top of its own lane
        with _get(plant.board_url) as response:
            page = response.read().decode()
        positions = card_order(page)
        assert positions[2] < positions[0] < positions[1]  # C, A, B
        assert board.get("C")["order"] == 0 and board.get("A")["order"] == 1 and board.get("B")["order"] == 2
        assert [t["id"] for t in board.ready(QUEUE)] == ["C", "A", "B"]  # drag order is claim order
        move("C", "queued")  # no before = the end of the lane
        assert [t["id"] for t in board.ready(QUEUE)] == ["A", "B", "C"]
        move("B", "triage")  # cross-lane, at the end
        move("C", "triage", "B")  # cross-lane, before B
        with _get(plant.board_url) as response:
            page = response.read().decode()
        triage_at = page.index("data-state='triage'")
        assert page.index("data-id='C'", triage_at) < page.index("data-id='B'", triage_at)
        assert board.get("B")["state"] == "triage" and board.get("C")["state"] == "triage"
    finally:
        stop.set()
        thread.join(timeout=10)


def test_factory_model_name_resolves_through_the_declaration_config(tmp_path):
    from circuitflow.models.cli import CliModel
    plant = factory(board=MemoryBoard(), project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("build", complete())], model="claude-code",
                    config={"models": {"claude-code": {
                        "provider": "cli", "cli": "claude-code",
                        "model": "claude-opus-5-5", "effort": "max"}}})
    resolved = plant._resolved_model(plant._effective_model())
    assert isinstance(resolved, CliModel)
    assert resolved.model_id == "claude-opus-5-5" and resolved.effort == "max"  # the binding, not the default
    # no CONFIG captured: the name travels to the registry, whose bare
    # claude-code defaults are Opus 5.5 at high effort
    bare = factory(board=MemoryBoard(), project=str(tmp_path), queue=QUEUE, lanes=1,
                   pipeline=[fake("build", complete())], model="claude-code")
    from circuitflow.models import make
    assert make(bare._effective_model()).effort == "high"


def test_station_own_model_beats_the_plant_model(tmp_path):
    plant_model = ScriptedModel(Reply(text="plant"))
    station_model = ScriptedModel(Reply(text="station"))

    @station(role="build", model=station_model)
    def tuned_build(work):
        return {"exit": "complete"}

    # the station's declared model wins over the plant/override model
    assert tuned_build._effective_model(override=plant_model) is station_model
    # a station with no model of its own takes the plant's
    assert make_station("build")._effective_model(override=plant_model) is plant_model
    # and a tuned station can name its model through its file's CONFIG
    @station(role="review", model="claude-code")
    def tuned_review(work):
        return {"exit": "complete"}

    tuned_review._globals = {"CONFIG": {"models": {"claude-code": {
        "provider": "cli", "cli": "claude-code", "model": "claude-opus-5-5", "effort": "max"}}}}
    resolved = tuned_review._effective_model(override=plant_model)
    assert resolved.model_id == "claude-opus-5-5" and resolved.effort == "max"


def test_served_board_multi_drag_moves_selection_as_block(tmp_path):
    import urllib.parse
    board = MemoryBoard([ticket("A"), ticket("B"), ticket("C"), ticket("D")])
    plant, stop, thread = _start_served_plant(board, tmp_path, board_ui=True, start_paused=True)
    try:
        def move(ids, to, before=None):
            form = {"ids": ",".join(ids), "id": ids[0], "to": to}
            if before is not None:
                form["before"] = before
            _post(plant.board_url + "/move", data=urllib.parse.urlencode(form).encode())

        move(["B", "C"], "queued", "A")  # the selection lands as a block before A
        assert [t["id"] for t in board.ready(QUEUE)] == ["B", "C", "A", "D"]
        with _get(plant.board_url) as response:
            page = response.read().decode()
        positions = [page.index("data-id='%s'" % tid) for tid in "BCAD"]
        assert positions == sorted(positions)
        move(["B", "C"], "triage")  # cross-lane: both file to Triage, order kept
        assert board.get("B")["state"] == "triage" and board.get("C")["state"] == "triage"
        move(["D", "A"], "triage", "B")  # insertion point inside the target lane
        triage = [t for t in board.list("triage")]
        assert [t["id"] for t in triage] == ["D", "A", "B", "C"]
        assert [t["id"] for t in board.ready(QUEUE)] == []
    finally:
        stop.set()
        thread.join(timeout=10)


def test_served_board_backlog_multi_drag_to_triage_lands_in_triage(tmp_path):
    import urllib.parse
    board = MemoryBoard([
        ticket("B1", list="Backlog"), ticket("B2", list="Backlog"), ticket("B3", list="Backlog"),
        ticket("T1", state="triage"), ticket("T2", state="triage"), ticket("T3", state="triage"),
    ])
    plant, stop, thread = _start_served_plant(board, tmp_path, board_ui=True, start_paused=True)
    try:
        _post(plant.board_url + "/move", data=urllib.parse.urlencode(
            {"id": "B1", "ids": "B1,B2", "to": "triage", "before": "T2"}).encode())
        assert board.get("B1")["state"] == "triage" and board.get("B1")["list"] == "triage"
        assert board.get("B2")["state"] == "triage"
        assert [t["id"] for t in board.list("triage")] == ["T1", "B1", "B2", "T2", "T3"]
        with _get(plant.board_url) as response:
            page = response.read().decode()
        triage_at = page.index("data-state='triage'")
        assert triage_at < page.index("data-id='B1'", triage_at) < page.index("data-id='T2'", triage_at)
    finally:
        stop.set()
        thread.join(timeout=10)


def _serve_started(plant, **kwargs):
    stop = threading.Event()
    options = {"poll_interval": 0.02, "stop_event": stop, "port": 0, "board_ui": True,
               "start_paused": True}
    options.update(kwargs)
    thread = threading.Thread(target=lambda: plant.serve(**options), daemon=True)
    thread.start()
    assert wait_for(lambda: plant.board_url is not None)
    return stop, thread


def test_served_board_card_menu_duplicate_decline_delete_dispatch(tmp_path):
    import urllib.parse
    calls = []

    def rec(name):
        def fn(work):
            calls.append(name)
            return {"exit": "complete", "summary": name}
        fn.__name__ = name
        return fn

    board = MemoryBoard([ticket("A")])
    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[rec("plan"), rec("build"), rec("validate")], gate="human")
    stop, thread = _serve_started(plant)
    try:
        def post(path, **fields):
            return _post(plant.board_url + path,
                         data=urllib.parse.urlencode(fields).encode())

        post("/duplicate", id="A")
        assert board.get("A-copy") is not None and board.get("A-copy")["state"] == "queued"
        post("/decline", id="A-copy")
        assert board.get("A-copy").get("declined")
        assert "A-copy" not in [t["id"] for t in board.ready(QUEUE)]  # declined is never claimed
        with _get(plant.board_url) as response:
            assert "data-id='A-copy'" not in response.read().decode()  # off the board
        post("/delete", id="A-copy")
        assert board.get("A-copy") is None
        post("/dispatch", id="A", station="validate")
        assert board.get("A")["dispatch"]["station"] == "validate"
        post("/plant/play")
        assert wait_for(lambda: board.get("A")["state"] == "review")
        assert calls == ["validate"]  # upstream stations skipped
    finally:
        stop.set()
        thread.join(timeout=10)


def test_spec_split_button_files_backlog_jobs_with_dependencies(tmp_path):
    import urllib.parse
    jobs = [
        {"title": "First job", "notes": "Objective\nthe first deliverable\nDone when\nit exists",
         "depends_on": []},
        {"title": "Second job", "notes": "Objective\nthe second deliverable\nDone when\nit exists",
         "depends_on": [1]},
    ]

    def split_replies():
        return [
            Reply(text="", tool_calls=[ToolCall(id="s1", name="split", arguments={"jobs": jobs})]),
            Reply(text="", tool_calls=[ToolCall(id="s2", name="complete",
                                                arguments={"summary": "filed"})]),
        ]

    scripted = ScriptedModel(*(split_replies() + split_replies()))
    board = MemoryBoard([ticket("S1", title="Big spec", kind="spec", list="specs",
                                notes="Build the whole thing")])
    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("build", complete())], gate="human", model=scripted)
    stop, thread = _serve_started(plant)
    try:
        def split():
            return _post(plant.board_url + "/spec-split",
                         data=urllib.parse.urlencode({"id": "S1"}).encode())

        split()
        backlog = [t for t in board.list() if t.get("list") == "Backlog"]
        assert [t["title"] for t in backlog] == ["First job", "Second job"]
        assert backlog[0]["parent_id"] == "S1" and backlog[1]["parent_id"] == "S1"
        assert backlog[1]["depends_on"] == [backlog[0]["id"]]
        assert backlog[0]["order"] < backlog[1]["order"]
        assert board.get("S1")["state"] == "queued"  # the spec itself stays put
        assert any(e.get("event") == "spec-split" for e in board.get("S1")["trail"])
        split()  # repeating a split files nothing twice
        assert len([t for t in board.list() if t.get("list") == "Backlog"]) == 2
    finally:
        stop.set()
        thread.join(timeout=10)


def test_spec_split_brief_file_overrides_the_builtin(tmp_path):
    from circuitflow.models.base import Reply as _Reply

    class CaptureModel:
        name = "capture"
        window = 128_000
        supports_tools = False  # delegated: exercises the one-shot JSON path

        def __init__(self):
            self.messages = None

        def complete(self, messages, tools=None, **kwargs):
            self.messages = messages
            return _Reply(text=json.dumps({"jobs": [
                {"title": "Only job", "notes": "Objective\nx\nDone when\ny",
                 "depends_on": []}]}))

    (tmp_path / "briefs").mkdir()
    (tmp_path / "briefs" / "spec-split.md").write_text("CUSTOM SPLIT BRIEF MARKER", encoding="utf-8")
    capture = CaptureModel()
    board = MemoryBoard([ticket("S1", title="Any spec", kind="spec", list="specs")])
    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("build", complete())], gate="human", model=capture)
    plant._start()
    filed = plant.run_spec_split("S1")
    assert filed == ["S1-1"]
    system = capture.messages[0]["content"]
    assert "CUSTOM SPLIT BRIEF MARKER" in system

    # and the built-in brief (no file) carries the research-first clause
    from circuitflow.factory import SPEC_SPLIT_BRIEF
    assert "RESEARCH FIRST" in SPEC_SPLIT_BRIEF and "depends_on" in SPEC_SPLIT_BRIEF


def test_spec_split_failure_records_trail_and_redirects_with_error(tmp_path):
    import urllib.parse
    import urllib.request

    def boom(spec):
        raise RuntimeError("model returned no text")

    board = MemoryBoard([ticket("S1", title="Fragile spec", kind="spec", list="specs")])
    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("build", complete())], gate="human", splitter=boom)
    stop, thread = _serve_started(plant)
    try:
        request = urllib.request.Request(
            plant.board_url + "/spec-split",
            data=urllib.parse.urlencode({"id": "S1"}).encode(), method="POST")
        with _get(request) as response:
            final_url = response.geturl()
        assert "split_error=S1" in final_url and "model%20returned%20no%20text" in final_url
        assert [t for t in board.list() if t.get("parent_id") == "S1"] == []  # nothing filed
        trail = board.get("S1")["trail"]
        assert any(e.get("event") == "spec-split-error" and "no text" in str(e.get("error"))
                   for e in trail)
    finally:
        stop.set()
        thread.join(timeout=10)


def test_board_surfaces_recent_search_failures(tmp_path, monkeypatch):
    from circuitflow import websearch

    websearch._reset_state()
    monkeypatch.setattr(websearch, "_fetch", lambda *a, **k: (403, "blocked", ""))
    monkeypatch.setattr(websearch, "_GAP_SECONDS", 0.0)
    try:
        assert websearch.web_search("anything")["ok"] is False
        plant, stop, thread = _start_served_plant(MemoryBoard([ticket("A")]), tmp_path,
                                                  board_ui=True, start_paused=True)
        try:
            with _get(plant.board_url) as response:
                page = response.read().decode()
            assert "Web search is having trouble" in page
            assert "circuitry" in page
        finally:
            stop.set()
            thread.join(timeout=10)
    finally:
        websearch._reset_state()


def test_board_tools_overview_search_and_fetch_parity(tmp_path):
    board = MemoryBoard([
        ticket("A"), ticket("T", state="triage", list="triage"),
        ticket("S", kind="spec", list="specs", title="Roadmap spec"),
    ])
    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("build", complete())])
    plant._start()
    tools = {fn.__name__: fn for fn in plant._board_tools()}
    # one investigation surface for manager, stations and the splitter
    assert {"board_search", "board_fetch", "board_overview"} <= set(tools)
    overview = tools["board_overview"]()
    assert overview["total"] == 3
    assert overview["lanes"]["triage"]["count"] == 1
    assert overview["lanes"]["specs"]["tickets"][0]["id"] == "S"
    assert [t["id"] for t in tools["board_search"]("triage")] == ["T"]  # lane word matches state
    assert [t["id"] for t in tools["board_search"]("roadmap")] == ["S"]
    assert tools["board_fetch"]("A")["id"] == "A"
    assert tools["board_fetch"]("ZZ")["error"]


def test_serve_can_start_paused(tmp_path):
    board = MemoryBoard([ticket("T1")])
    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("build", complete())])
    stop = threading.Event()
    thread = threading.Thread(
        target=lambda: plant.serve(poll_interval=0.02, stop_event=stop, start_paused=True, board_ui=True), daemon=True)
    thread.start()
    try:
        time.sleep(0.4)
        assert board.get("T1")["state"] == "queued"  # paused from the start: nothing claimed
        import urllib.request
        assert wait_for(lambda: plant.board_url is not None)
        with urllib.request.urlopen(plant.board_url, timeout=5) as response:
            html = response.read().decode()
        assert "▶ Run</button>" in html and "▶ Play</button>" not in html  # Circuitry's Run/Stop wording
    finally:
        stop.set()
        thread.join(timeout=10)


def test_factory_code_config_equivalents_with_panel_precedence(tmp_path):
    import json as _json
    (tmp_path / ".circuitflow").mkdir(parents=True)
    (tmp_path / ".circuitflow" / "config.json").write_text(_json.dumps({
        "model": "panel-model", "loopbackRetries": 1, "houseRules": "panel rules",
    }))
    seen = []

    def build(work):
        seen.append(dict(work))
        return {"exit": "complete", "summary": "built"}

    plant = factory(board=MemoryBoard([ticket()]), project=str(tmp_path), queue=QUEUE,
                    lanes=3, pipeline=[fake("build", build)], model="code-model",
                    max_steps=7, house_rules="code rules", max_threads=1)
    # Panel values override code defaults; code supplies the rest.
    assert plant._effective_model() == "panel-model"
    assert plant._effective_max_steps() == 7
    assert plant._effective_lanes() == 1
    assert plant.describe()["config"]["model"] == "code-model"
    plant.once()
    assert seen and seen[0]["house_rules"] == "panel rules"


def test_session_wall_clock_cap():
    from circuitflow.harness.session import Session, SessionTimeout

    session = Session(ScriptedModel(), "brief", duration=-1)
    with pytest.raises(SessionTimeout):
        session.run({"id": 1})


def test_serve_without_a_board_driven_by_the_board_object(tmp_path):
    # Headless mode: no board UI emitted; the plant feeds purely from the
    # board object it was handed (an adapter stands in for Jira/GitHub here).
    board = MemoryBoard([ticket("T1")])
    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("build", complete())])
    stop = threading.Event()
    result = {}

    def run():
        result.update(plant.serve(poll_interval=0.02, stop_event=stop, board_ui=False))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        assert wait_for(lambda: board.get("T1")["state"] == "done")
        assert plant.board_url is None
    finally:
        stop.set()
        thread.join(timeout=10)
    assert result.get("board_url") is None


def test_board_username_from_code_config_is_enforced_at_login(tmp_path):
    import urllib.error
    import urllib.parse
    import urllib.request

    board = MemoryBoard([ticket("T1")])
    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("build", complete())], board_username="john.wylie@me.com")
    stop = threading.Event()
    thread = threading.Thread(
        target=lambda: plant.serve(poll_interval=0.02, stop_event=stop, port=0,
                                   board_ui=True, password="pw-test"), daemon=True)
    thread.start()
    try:
        assert wait_for(lambda: plant.board_url is not None)
        with _get(plant.board_url + "/login") as response:
            assert "value='john.wylie@me.com'" in response.read().decode()
        wrong_user = urllib.request.Request(
            plant.board_url + "/login",
            data=urllib.parse.urlencode({"username": "someone-else", "password": "pw-test"}).encode(),
            method="POST")
        with pytest.raises(urllib.error.HTTPError) as caught:
            _get(wrong_user)
        assert caught.value.code == 401
    finally:
        stop.set()
        thread.join(timeout=10)


def test_promoted_mirror_issue_is_claimable_from_queued(tmp_path):
    # Circuitry parity: dragging an issue onto Queued creates a ticket the
    # plant claims next poll (queue status/label stamped at promotion).
    from circuitflow.board_server import BoardServer

    board = MemoryBoard([
        {"id": "GH-7", "title": "From GitHub", "list": "github", "state": "queued",
         "status": "Open", "labels": ["bug"],
         "issue": {"provider": "github", "number": 7}},
    ])
    server = BoardServer(board, queue=QUEUE)
    server.move_to_column("GH-7", "queued")
    taken = board.get("GH-7-taken")
    assert taken["status"] == QUEUE["status"] and QUEUE["label"] in taken["labels"]
    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("build", complete())])
    plant.once()
    assert board.get("GH-7-taken")["state"] == "done"


def test_github_jira_code_config_seeds_the_project_config(tmp_path):
    import json as _json

    plant = factory(board=MemoryBoard(), project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("build", complete())],
                    github={"enabled": True, "repo": "orbitly/platform"},
                    jira={"enabled": True, "site": "orbitly.atlassian.net", "project": "ORB"})
    plant._start()
    saved = _json.loads((tmp_path / ".circuitflow" / "config.json").read_text())
    assert saved["integrations"]["github"]["repo"] == "orbitly/platform"
    assert saved["integrations"]["jira"]["project"] == "ORB"
    assert plant.describe()["config"]["integrations"]["github"]["enabled"] is True


def test_default_manager_groups_features_one_per_lane():
    from circuitflow.factory import DefaultManager

    ready = [
        ticket("A", parent_id="SPEC-1"), ticket("B", parent_id="SPEC-1"),
        ticket("C"),
    ]
    plan = DefaultManager(worktree_scope="spec", worktrees=True).plan(ready, 2)
    assert [a["ticket_id"] for a in plan] == ["A", "C"]  # one feature per lane this claim
    assert plan[0]["feature"] == {"id": "SPEC-1", "members": ["A", "B"], "order": 0, "reason": "spec parent"}
    assert plan[0]["worktree"] == {"key": "SPEC-1", "scope": "spec"}  # the feature shares one tree
    assert plan[1]["lane"] == 1
    # A dependency chain is one feature too, served in order: with X done
    # (no longer in the ready list), Y is the chain's next link.
    chained = DefaultManager().plan([ticket("Y", depends_on=["X"])], 2, frozenset({"X"}))
    assert [a["ticket_id"] for a in chained] == ["Y"]
    assert chained[0]["feature"]["id"] == "Y"


def _init_git(path):
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.name", "T"], check=True)
    subprocess.run(["git", "-C", str(path), "commit", "-q", "--allow-empty", "-m", "init"], check=True)


def test_lands_as_shared_overrides_the_worktree_policy(tmp_path):
    # The spec's Lands-as is user data and beats the factory worktree scope:
    # shared builds in the main checkout even under a spec-scope policy.
    _init_git(tmp_path)
    board = MemoryBoard([
        ticket("SPEC-1", kind="spec", list="specs", lands_as="shared"),
        ticket("A", parent_id="SPEC-1"),
    ])
    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=2,
                    worktrees=True, worktree_scope="spec",
                    pipeline=[fake("build", complete())],
                    gate="human", gate_handler=approve)
    plant.once()
    assert board.get("A")["worktree_decision"] is False
    assert board.get("A")["thread_group"]["lands_as"] == "shared"


def test_lands_as_branch_decides_the_feature_tree(tmp_path):
    _init_git(tmp_path)
    board = MemoryBoard([
        ticket("SPEC-2", kind="spec", list="specs", lands_as="branch"),
        ticket("A", parent_id="SPEC-2"),
    ])
    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=2,
                    worktrees=True,
                    pipeline=[fake("build", complete())],
                    gate="human", gate_handler=approve)
    plant.once()
    assert board.get("A")["worktree_decision"] == {
        "key": "SPEC-2", "scope": "spec", "lands_as": "branch"}


def test_experimental_feature_is_held_at_integrate_until_promoted(tmp_path):
    _init_git(tmp_path)

    def make_board():
        # The spec itself is already Done (approved earlier); only its
        # ticket walks here, so no split child muddies the last-member rule.
        return MemoryBoard([
            ticket("SPEC-3", kind="spec", list="done", state="done", lands_as="experimental"),
            ticket("A", parent_id="SPEC-3"),
        ])

    def integrate(work):
        return {"exit": "complete", "summary": "merged"}

    # Not promoted: Integrate holds, named, and never runs.
    board = make_board()
    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=2,
                    pipeline=[fake("build", complete())],
                    then=[fake("integrate", integrate)],
                    gate="human", gate_handler=approve)
    report = plant.once()
    assert report["then"][0]["exit"] == "held"
    assert "experimental" in report["then"][0]["summary"]

    # Promoted at the gate (user flips Lands-as while the ticket sits in
    # Review): the same pass now integrates.
    board = make_board()
    merged = []

    def integrate2(work):
        merged.append(work)
        return {"exit": "complete", "summary": "merged"}

    def promote(tickets):
        board.update("SPEC-3", lands_as="branch")
        return approve(tickets)

    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=2,
                    pipeline=[fake("build", complete())],
                    then=[fake("integrate", integrate2)],
                    gate="human", gate_handler=promote)
    report = plant.once()
    assert merged and report["then"][0]["exit"] == "complete"


def test_dead_ticket_triages_its_dependents(tmp_path):
    board = MemoryBoard([ticket("T1"), ticket("T2", depends_on=["T1"])])

    def build(work):
        return {"exit": "give_up", "reason": "the thing is impossible"}

    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=2,
                    pipeline=[fake("build", build)])
    plant.once()
    assert board.get("T1")["state"] == "triage"
    assert board.get("T2")["state"] == "triage"
    assert "T1" in board.get("T2")["trail"][-1]["reason"]


def test_spec_is_claimed_first_and_split_on_approval(tmp_path):
    board = MemoryBoard([
        ticket("SPEC-9", title="Import from CSV", kind="spec", list="specs", notes="Goal\n- import rows"),
        ticket("T1"),
    ])
    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("plan", complete("planned")), fake("build", complete())],
                    gate="human", gate_handler=approve)
    plant.once()
    assert board.get("SPEC-9")["state"] == "done"
    filed = [t for t in board.list() if t.get("parent_id") == "SPEC-9"]
    assert len(filed) == 1 and filed[0]["list"] == "Backlog" and filed[0]["state"] == "queued"


def test_loopback_routes_the_incoming_envelope_and_memory(tmp_path):
    board = MemoryBoard([ticket()])
    builds = []

    def plan(work):
        return {"exit": "complete", "summary": "mapped", "for_build": {"files": ["a.py"]}}

    def build(work):
        builds.append(dict(work))
        return {"exit": "complete", "summary": "built"}

    def validate(work):
        if len(builds) == 1:
            return {"exit": "send_back", "findings": "nope"}
        return {"exit": "complete", "summary": "ok"}

    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("plan", plan), fake("build", build), fake("validate", validate)],
                    loopbacks={"validate": "build"})
    plant.once()
    assert builds[0]["plan_for_build"] == {"files": ["a.py"]}
    # Re-entry: incoming envelope (no validate artifact), findings + memory ride along.
    assert "validate" not in builds[1].get("artifacts", {})
    assert builds[1]["findings"] == "nope"
    assert "Last pass here" in builds[1].get("memory", "")


def test_integrate_holds_while_a_feature_sibling_is_still_walking(tmp_path):
    board = MemoryBoard([
        ticket("A", parent_id="SPEC-1"), ticket("B", parent_id="SPEC-1"),
    ])
    integrated = []

    def integrate(work):
        integrated.append(work)
        return {"exit": "complete", "summary": "merged"}

    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("build", complete())], then=[fake("integrate", integrate)],
                    gate="human", gate_handler=approve)
    report = plant.once()
    assert integrated == []  # B still queued: the tree is held, never partial
    assert report["then"][0]["exit"] == "held"


def test_station_board_tools_search_the_board(tmp_path):
    model = ScriptedModel(
        Reply(text="", tool_calls=[ToolCall(id="c1", name="board_search", arguments={"query": "sprocket"})]),
        Reply(text="", tool_calls=[ToolCall(id="c2", name="complete", arguments={"summary": "searched"})]),
    )
    source = (
        "from circuitflow import station\n\n"
        "@station(role='build', model=MODEL)\n"
        "def build(work: dict) -> dict:\n"
        "    'Build it.'\n"
    )
    namespace = {"__name__": "flow_module", "__file__": str(tmp_path / "flow.py"), "MODEL": model}
    exec(source, namespace)
    board = MemoryBoard([ticket("T1", title="Sprocket ticket"), ticket("T2", title="Other work")])
    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[namespace["build"]])
    plant.once()
    assert board.get("T1")["state"] == "done"
    tool_messages = [str(m) for call in model.calls for m in call["messages"] if m.get("role") == "tool"]
    assert any("T1" in m for m in tool_messages)


def test_candidate_clusters_scaffold_attention():
    # Parity with Circuitry's candidateClusters: rare shared tokens cluster,
    # stopwords/ubiquitous words do not.
    from circuitflow.factory import _candidate_clusters

    clusters = _candidate_clusters([
        ticket("n1", title="Task alpha", notes="issues auth tokens at sign-in"),
        ticket("n2", title="Task beta", notes="guard the page using tokens"),
        ticket("n3", title="notes", notes="refresh tokens before expiry"),
        ticket("x1", title="Write release notes"),
    ])
    token_cluster = next(c for c in clusters if "n1" in c["members"])
    assert {"n2", "n3"} <= set(token_cluster["members"])
    assert "tokens" in token_cluster["tokens"]
    assert _candidate_clusters([ticket("x1", title="Task update work item")]) == []


def test_manager_session_overlay_groups_and_comments(tmp_path):
    scripted = ScriptedModel(
        Reply(text="", tool_calls=[ToolCall(id="s1", name="schedule", arguments={
            "features": [{"name": "sprocket-fix", "members": ["A", "B"], "reason": "same sprocket area"}],
            "comments": [{"itemId": "A", "text": "chained by manager"}],
        })]),
        Reply(text="", tool_calls=[ToolCall(id="s2", name="complete", arguments={"summary": "planned"})]),
    )
    board = MemoryBoard([
        ticket("A", title="Sprocket whines"), ticket("B", title="Sprocket gear teeth worn"),
        ticket("C", title="Unrelated docs typo"),
    ])
    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=2,
                    pipeline=[fake("build", complete())], utility_model=scripted)
    plant.once()
    a = board.get("A")
    assert a["state"] == "done"
    assert a["thread_group"]["id"] == "feat-sprocket-fix"
    assert a["worktree_decision"] is False  # worktrees off in this plant: manager decided none
    assert any(e.get("station") == "manager" and "chained by manager" in str(e.get("text")) for e in a["trail"])
    # B was grouped behind A on the same feature: not claimed in this batch.
    assert board.get("B")["state"] == "queued"


def test_manager_overlay_cannot_break_a_settled_floor_chain(tmp_path):
    # Bench-hardened merge (parity with Circuitry): a session that regroups
    # settled tickets by topic must not overwrite the user-row chain.
    scripted = ScriptedModel(
        Reply(text="", tool_calls=[ToolCall(id="s1", name="schedule", arguments={
            "features": [{"name": "sprocket-topic", "members": ["X", "Y", "Z"], "reason": "same sprocket topic"}],
        })]),
        Reply(text="", tool_calls=[ToolCall(id="s2", name="complete", arguments={"summary": "planned"})]),
    )
    board = MemoryBoard([
        ticket("X", title="Sprocket foundation", parent_id="SPEC-1"),
        ticket("Y", title="Sprocket dependent", parent_id="SPEC-1"),
        ticket("Z", title="Sprocket polishing (independent)"),
    ])
    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=2,
                    pipeline=[fake("build", complete())], utility_model=scripted)
    plant.once()
    x = board.get("X")
    # The floor chain stands whole; Z was not false-linked into it.
    assert x["thread_group"]["members"] == ["X", "Y"]
    assert board.get("Z")["thread_group"]["members"] == ["Z"]


def test_board_crud_and_move_api(tmp_path):
    from circuitflow import (create_ticket, delete_ticket, get_ticket, list_tickets,
                             move_ticket, update_ticket)
    from circuitflow.board import SqliteBoard as _SqliteBoard

    for board in (MemoryBoard(), _SqliteBoard(tmp_path / "b.sqlite3")):
        create_ticket(board, ticket("A"))
        create_ticket(board, ticket("B"))
        create_ticket(board, ticket("C"))
        assert get_ticket(board, "B")["title"] == "Ticket B"
        assert get_ticket(board, "ZZ") is None
        assert [t["id"] for t in list_tickets(board, "queued")] == ["A", "B", "C"]
        update_ticket(board, "B", priority=1)
        assert board.get("B")["priority"] == 1
        moved = move_ticket(board, "C", before_id="A")  # top of A's lane
        assert moved["order"] == 0
        assert [t["id"] for t in board.list("queued")] == ["C", "A", "B"]
        moved = move_ticket(board, "C", state="triage", to_list="triage")
        assert moved["state"] == "triage" and moved["list"] == "triage"
        assert any(e.get("event") == "move" for e in moved["trail"])
        delete_ticket(board, "B")
        assert get_ticket(board, "B") is None
        with pytest.raises(KeyError):
            move_ticket(board, "ZZ", state="triage")


def test_move_ticket_falls_back_to_update_without_board_move():
    from circuitflow.board import move_ticket

    class LegacyBoard(MemoryBoard):
        move = None  # no move surface: the helper must fall back to update

    board = LegacyBoard([ticket("A"), ticket("B")])
    moved = move_ticket(board, "B", before_id="A")
    assert moved["order"] == 0
    assert [t["id"] for t in board.list("queued")] == ["B", "A"]


def test_factory_works_end_to_end_on_an_invented_project(tmp_path):
    # THE SANDBOX RUN (owner, 2026-12-15): a complete plant walk over an
    # invented project in a temp folder — never a real repo. Scripted
    # stations (mechanics), seeded board covering every Lands-as mode, a
    # dependency chain, and a roadblock with a dependent. Asserts the
    # whole shape: claims → walks → gate → integrate holds → ledger travel.
    _init_git(tmp_path)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "shared.ts").write_text("// invented fixture code\n")
    board = MemoryBoard([
        ticket("SPEC-SHARED", kind="spec", list="done", state="done", lands_as="shared"),
        ticket("A", title="Shared step one", parent_id="SPEC-SHARED"),
        ticket("B", title="Shared step two", parent_id="SPEC-SHARED", depends_on=["A"]),
        ticket("SPEC-BRANCH", kind="spec", list="done", state="done", lands_as="branch"),
        ticket("C", title="Branch epic ticket", parent_id="SPEC-BRANCH"),
        ticket("SPEC-EXP", kind="spec", list="done", state="done", lands_as="experimental"),
        ticket("D", title="Experimental spike", parent_id="SPEC-EXP", depends_on=["C"]),
        ticket("R", title="Roadblock ticket", parent_id="SPEC-SHARED"),
        ticket("S", title="Dependent of roadblock", depends_on=["R"]),
    ])
    built: List[Dict[str, Any]] = []
    integrated: List[Dict[str, Any]] = []

    def plan(work):
        return {"exit": "complete", "summary": "planned", "files": ["src/shared.ts"]}

    def build(work):
        built.append(dict(work))
        if work.get("id") == "R":
            return {"exit": "give_up", "reason": "the reference asset does not exist anywhere in the project"}
        return {"exit": "complete", "summary": "built", "files": ["src/shared.ts"]}

    def integrate(work):
        integrated.append(work)
        return {"exit": "complete", "summary": "merged"}

    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=2,
                    worktrees=True,
                    pipeline=[fake("plan", plan), fake("build", build)],
                    then=[fake("integrate", integrate)],
                    gate="human", gate_handler=approve)
    reports = []
    terminal = {"A", "B", "C", "D", "R", "S"}
    for _ in range(8):
        reports.append(plant.once())
        if all((board.get(t) or {}).get("state") in ("done", "triage") for t in terminal):
            break

    # End states: happy paths done, roadblock + its dependent triaged.
    for tid in ("A", "B", "C", "D"):
        assert board.get(tid)["state"] == "done", tid
    assert board.get("R")["state"] == "triage"
    assert board.get("S")["state"] == "triage"

    # Workspace decisions came from the specs' selectors.
    assert board.get("A")["worktree_decision"] is False  # shared: main checkout
    assert board.get("C")["worktree_decision"]["lands_as"] == "branch"
    assert board.get("D")["worktree_decision"]["lands_as"] == "experimental"

    # The ledger travelled: A's files stamped on the shared spec, and B's
    # build envelope carried the slice (no rediscovery).
    spec_ledger = board.get("SPEC-SHARED")["ledger"]
    assert any(e.get("kind") == "file" and e.get("file") == "src/shared.ts" for e in spec_ledger)
    assert any(e.get("kind") == "roadblock" for e in spec_ledger)
    b_build = next(w for w in built if w.get("id") == "B")
    assert "src/shared.ts" in b_build.get("spec_ledger", "")

    # Integrate held every pass it saw: pass 1 by the last-member rule
    # (B still live behind A), pass 2 by the experimental D. The merge
    # station itself never ran — held whole, never partial. (The promoted
    # experimental merges in test_experimental_feature_is_held_… above.)
    then_results = [t for r in reports for t in r.get("then", [])]
    assert then_results and all(t["exit"] == "held" for t in then_results)
    assert any("experimental" in t.get("summary", "") for t in then_results)
    assert integrated == []


def test_line_manager_reallocates_an_allocation_roadblock_internally(tmp_path):
    # A give_up caused by allocation (wrong branch checked out) goes back
    # to Queued under the manager — the user never sees Triage — and the
    # next pass completes it.
    from circuitflow.factory import _classify_roadblock

    assert _classify_roadblock("the wrong branch is checked out", "build")["action"] == "reallocate"
    assert _classify_roadblock("provider 503, connection timed out", "plan")["class"] == "infra"
    defect = _classify_roadblock("the named asset does not exist anywhere", "build")
    assert defect["action"] == "triage" and "What should change" in defect["question"]

    _init_git(tmp_path)
    board = MemoryBoard([ticket("ALLOC")])
    attempts = {"build": 0}

    def build(work):
        attempts["build"] += 1
        if attempts["build"] == 1:
            return {"exit": "give_up", "reason": "the wrong branch is checked out in this worktree"}
        return {"exit": "complete", "summary": "built on retry"}

    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    worktrees=True,
                    pipeline=[fake("plan", complete("planned")), fake("build", build)],
                    gate="human", gate_handler=approve)
    first = plant.once()
    assert first["tickets"]["ALLOC"] == "requeued"
    assert board.get("ALLOC")["state"] == "queued"  # NOT triage: manager resolved it
    assert board.get("ALLOC")["roadblock_retries"] == 1
    assert any("classified as allocation" in str(e.get("text") or "") for e in board.get("ALLOC")["trail"])
    plant.once()
    assert board.get("ALLOC")["state"] == "done"


def test_capability_probe_reports_visual_availability_honestly(tmp_path, monkeypatch):
    # A deployed plant must not assume a browser: the probe reports the
    # chromium/playwright/tool-grant truth, describe() carries it, and a
    # review station on a browser-less plant is told to pass on visual.
    from circuitflow.factory import _probe_capabilities

    caps = _probe_capabilities(models={"model": "strata", "utility_model": "strata", "fallback_model": None})
    assert {"browser_binary", "playwright", "station_browser_tools", "visual_review_available", "models"} <= set(caps)
    assert caps["models"]["model"] == "strata"
    # Review/visualqa carry shell, so station_browser_tools is true; visual
    # review availability tracks the installed browser runtime honestly.
    assert caps["station_browser_tools"] is True
    assert caps["visual_review_available"] is bool(caps["browser_binary"] or caps["playwright"])
    plant = factory(board=MemoryBoard([ticket()]), project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("build", complete())])
    assert plant.describe()["capabilities"]["visual_review_available"] == caps["visual_review_available"]

    seen: List[Dict[str, Any]] = []

    def review(work):
        seen.append(dict(work))
        return {"exit": "complete", "summary": "no visual surface"}

    import importlib
    factory_module = importlib.import_module("circuitflow.factory")
    monkeypatch.setattr(factory_module, "_probe_capabilities", lambda models=None: {
        "browser_binary": None, "playwright": False, "station_browser_tools": True,
        "visual_review_available": False, "models": models or {},
    })
    plant = factory(board=MemoryBoard([ticket("T1")]), project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("review", review)])
    plant.once()
    assert "No browser tooling" in seen[0].get("visual_note", "")


def test_ledger_stamps_git_derived_files_when_station_reports_none(tmp_path):
    # Live stations often return no structured `files` (the Strata sandbox
    # run: ledger would have been empty). The plant stamps what git saw.
    _init_git(tmp_path)
    board = MemoryBoard([ticket("T1")])

    def build(work):
        (tmp_path / "src").mkdir(exist_ok=True)
        (tmp_path / "src" / "real.ts").write_text("export const x = 1\n")
        return {"exit": "complete", "summary": "built (no files field)"}

    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("build", build)])
    plant.once()
    ledger = board.get("T1").get("ledger") or []
    assert any(e.get("kind") == "file" and e.get("file") == "src/real.ts" for e in ledger)


def test_lease_stamps_from_plan_and_audits_build_outside_it(tmp_path):
    # THE LEASE (parity): Plan's file map stamps the ticket lease; Build
    # files outside it are named on the trail (shared-checkout audit).
    board = MemoryBoard([ticket("T1")])

    def plan(work):
        return {"exit": "complete", "summary": "planned", "files": ["src/planned.ts"]}

    def build(work):
        return {"exit": "complete", "summary": "built", "files": ["src/planned.ts", "src/extra.ts"]}

    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("plan", plan), fake("build", build)])
    plant.once()
    assert board.get("T1")["lease"] == ["src/planned.ts"]
    assert any(e.get("event") == "lease-violation" and "src/extra.ts" in str(e.get("text") or "")
               for e in board.get("T1")["trail"])


def test_line_manager_classifies_loopback_exhaustion_too(tmp_path):
    # An exhausted send_back (not just give_up) reaches the line manager:
    # allocation cause → requeued internally, never Triage.
    _init_git(tmp_path)
    board = MemoryBoard([ticket("EXH")])

    def validate(work):
        return {"exit": "send_back", "findings": "the wrong branch is checked out in this worktree"}

    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    worktrees=True,
                    pipeline=[fake("plan", complete("planned")), fake("build", complete("built")),
                              fake("validate", validate)],
                    loopbacks={"validate": "build"})
    report = plant.once()
    assert report["tickets"]["EXH"] == "requeued"
    assert board.get("EXH")["state"] == "queued"
    assert board.get("EXH")["roadblock_retries"] == 1
    assert any("classified as allocation" in str(e.get("text") or "") for e in board.get("EXH")["trail"])


def test_llm_line_manager_classifier_overrides_the_deterministic_floor(tmp_path):
    # The deterministic classifier calls this reason a ticket defect; the
    # utility-model session (scripted here) reads it as allocation and
    # the ticket is requeued internally instead of reaching Triage.
    _init_git(tmp_path)
    scripted = ScriptedModel(
        Reply(text="", tool_calls=[ToolCall(id="c1", name="classify", arguments={
            "class": "allocation", "note": "a fresh pass in the right lane fixes this"})]),
        Reply(text="", tool_calls=[ToolCall(id="c2", name="complete", arguments={"summary": "classified"})]),
    )
    board = MemoryBoard([ticket("ALLOC")])
    attempts = {"build": 0}

    def build(work):
        attempts["build"] += 1
        if attempts["build"] == 1:
            return {"exit": "give_up", "reason": "the story is murky and nobody can tell"}
        return {"exit": "complete", "summary": "built"}

    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("build", build)],
                    gate="human", gate_handler=approve, utility_model=scripted)
    first = plant.once()
    assert first["tickets"]["ALLOC"] == "requeued"
    assert board.get("ALLOC")["state"] == "queued"


def test_lease_falls_back_to_the_spec_ledger_footprint(tmp_path):
    # Plan reported no structured files (the live-run shape): the lease
    # falls back to the spec ledger footprint and persists on the ticket;
    # Build files outside it are audited by name.
    board = MemoryBoard([
        ticket("SPEC-1", kind="spec", list="done", state="done",
               ledger=[{"kind": "file", "file": "src/prev.ts", "station": "build",
                        "ticket_id": "PREV", "at": 1.0}]),
        ticket("T1", parent_id="SPEC-1"),
    ])

    def plan(work):
        return {"exit": "complete", "summary": "planned (no files field)"}

    def build(work):
        return {"exit": "complete", "summary": "built", "files": ["src/prev.ts", "src/new.ts"]}

    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("plan", plan), fake("build", build)])
    plant.once()
    assert board.get("T1")["lease"] == ["src/prev.ts"]
    assert any(e.get("event") == "lease-violation" and "src/new.ts" in str(e.get("text") or "")
               for e in board.get("T1")["trail"])


def test_token_usage_format():
    from circuitflow.board_server import format_token_count, format_token_usage
    assert format_token_count(50_000) == "0.05m"
    assert format_token_count(1_250_000) == "1.25m"
    assert format_token_usage({"input": 50_000, "output": 1_250_000}) == "0.05m/1.25m"
    assert format_token_usage({"input": 999, "output": 1_500}) == "999/2k"
    assert format_token_usage(None) == "0/0"


def test_factory_records_station_token_usage(tmp_path):
    def build(work):
        return {"exit": "complete", "summary": "built",
                "usage": {"prompt": 50_000, "completion": 1_250_000}}

    board = MemoryBoard([ticket("T1")])
    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("build", build)])
    plant.once()
    assert plant.token_usage() == {"input": 50_000, "output": 1_250_000}
    saved = json.loads((tmp_path / ".circuitflow" / "config.json").read_text())
    assert saved["tokenUsage"] == {"input": 50_000, "output": 1_250_000}
    # A second plant on the same project resumes the tally, not zeroes it.
    plant2 = factory(board=MemoryBoard([ticket("T2")]), project=str(tmp_path), queue=QUEUE,
                     lanes=1, pipeline=[fake("build", build)])
    plant2.once()
    assert plant2.token_usage() == {"input": 100_000, "output": 2_500_000}


def test_served_board_token_footer_shows_when_enabled(tmp_path):
    (tmp_path / ".circuitflow").mkdir(parents=True)
    (tmp_path / ".circuitflow" / "config.json").write_text(json.dumps({
        "showTokenUsage": True,
        "tokenUsage": {"input": 50_000, "output": 1_250_000},
    }))
    board = MemoryBoard([ticket("T1", title="Widget sprocket")])
    plant, stop, thread = _start_served_plant(board, tmp_path, board_ui=True)
    try:
        assert wait_for(lambda: board.get("T1")["state"] == "review")
        with _get(plant.board_url) as response:
            page = response.read().decode()
        assert "id='tokenFooter'" in page
        assert ">0.05m/1.25m<" in page
        assert "Tokens in / out: 50,000 / 1,250,000" in page
        # The panel switch itself is there to turn it off again.
        assert "name='showTokenUsage'" in page
    finally:
        stop.set()
        thread.join(timeout=10)


def test_served_board_refuses_a_non_loopback_bind_without_a_password(tmp_path):
    plant = factory(board=MemoryBoard([ticket()]), project=str(tmp_path), queue=QUEUE,
                    lanes=1, pipeline=[fake("build", complete())])
    with pytest.raises(Exception, match="without a password"):
        plant.serve(host="0.0.0.0", port=0, board_ui=True, stop_event=threading.Event())
    assert not plant._running


def test_budget_tokens_stops_claiming_until_raised(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # the usage tally persists under .circuitflow/
    board = MemoryBoard([ticket()])
    plant = factory(board=board, project=".", queue=QUEUE, lanes=1,
                    pipeline=[fake("plan", complete())],
                    gate="human", gate_handler=approve)
    plant._record_token_usage({"input": 80, "output": 80})
    plant.budget_tokens = 100
    report = plant.once()
    assert report["tickets"] == {}          # ceiling met: nothing claimed
    assert plant._budget_exceeded() is True
    plant.budget_tokens = 1000
    report = plant.once()
    assert "T1" in report["tickets"]        # raising the cap resumes

def test_factory_gate_inspection_and_disposition(tmp_path):
    board = MemoryBoard([ticket("T1")])
    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("build", complete())], gate="human",
                    gate_handler=lambda tickets: {})
    # Run the pass in a thread so it parks at the gate and holds.
    import threading
    result = {}
    def run():
        result["report"] = plant.once()
    th = threading.Thread(target=run)
    th.start()
    for _ in range(100):
        if plant.pending_approvals():
            break
        time.sleep(0.01)
    assert plant.pending_approvals()
    assert plant.gate_state.pending_ids() == ["T1"]
    updated = plant.approve("T1", note="ship it")
    assert updated["state"] == "done"
    th.join(5)
    assert not th.is_alive()
    assert plant.gate_state.decision("T1")["state"] == "done"
    assert result["report"]["tickets"] == {"T1": "done"}
    with pytest.raises(ValueError, match="not parked"):
        plant.approve("T1")


def test_review_skip_visual_fast_path_suppresses_checklist_hint(tmp_path):
    seen = []

    def plan(work):
        return {"exit": "complete", "summary": "planned",
                "for_check": "skip-visual — API only, no rendered surface"}

    def review(work):
        seen.append(dict(work))
        return {"exit": "complete", "summary": "no visual surface — nothing to review"}

    board = MemoryBoard([ticket("T1", title="Add an API endpoint", notes="API only, no UI")])
    plant = factory(board=board, project=str(tmp_path), queue=QUEUE, lanes=1,
                    pipeline=[fake("plan", plan), fake("review", review)])
    plant.once()
    assert "SKIP-VISUAL MARK" in seen[0].get("skip_visual", "")
    assert "checklist_hint" not in seen[0]

    # Validate still gets its checklist hint for the API surface.
    seen_validate = []

    def validate(work):
        seen_validate.append(dict(work))
        return {"exit": "complete", "summary": "unit tests pass"}

    board2 = MemoryBoard([ticket("T1", title="Add an API endpoint", notes="API only, no UI")])
    plant2 = factory(board=board2, project=str(tmp_path), queue=QUEUE, lanes=1,
                     pipeline=[fake("plan", plan), fake("validate", validate)])
    plant2.once()
    assert "api" in seen_validate[0].get("checklist_hint", "")
