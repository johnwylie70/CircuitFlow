"""Fleet: factory self-description, inbox/actions over HTTP, the Fleet
Manager registry/keys/sync, flow evaluation, and the connect handshake."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request

import pytest

from circuitflow import FleetManager, RemoteFactory, factory
from circuitflow.board import MemoryBoard
from circuitflow.board_server import BoardConfig, BoardServer
from circuitflow.fleet import (FleetError, apply_fleet_action,
                               file_remote_ticket)
from circuitflow.fleet_server import FleetServer, FleetStore


def wait_for(predicate, timeout=10.0, interval=0.02):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


def _complete(work):
    return {"exit": "complete", "summary": "done"}


_complete.__name__ = "build"


def _message(title="From elsewhere", external_id="ext-1", from_ref="circuitflow:backend"):
    return {"from_ref": from_ref, "external_id": external_id,
            "ticket": {"title": title, "notes": "details"}}


# -- pure board logic -----------------------------------------------------------

def test_inbox_files_to_backlog_once_and_never_claims_from_there():
    board = MemoryBoard()
    first = file_remote_ticket(board, _message())
    second = file_remote_ticket(board, _message(title="A twin"))
    assert first["deduped"] is False and second["deduped"] is True
    assert second["ticket"]["id"] == first["ticket"]["id"]
    ticket = board.get(first["ticket"]["id"])
    assert ticket["list"] == "Backlog" and ticket["state"] == "queued"
    assert ticket["fleet"]["from_ref"] == "circuitflow:backend"
    assert board.ready({}) == []  # Backlog is shelf stock, never claimed


def test_file_remote_ticket_seeds_the_sender_tail_as_arrived_rows():
    # The contract's wire tail: the sender's pass/hop-level rows land on the
    # filed ticket as arrived rows carrying their origin factory — the
    # authorship/origin row (fleet.file) stays first.
    board = MemoryBoard()
    raw = _message()
    raw["trail"] = [{"event": "routed", "lane": "QA"},
                    {"event": "gate-dispose", "disposition": "done"}]
    out = file_remote_ticket(board, raw)
    trail = out["ticket"]["trail"]
    assert trail[0]["event"] == "fleet.file"
    assert [r["event"] for r in trail[1:]] == ["routed", "gate-dispose"]
    assert all(r.get("origin") == "circuitflow:backend" for r in trail[1:])


def test_inbox_rejects_queue_target_and_bad_tickets():
    board = MemoryBoard()
    bad = _message()
    bad["target_list"] = "Queued"
    with pytest.raises(ValueError, match="Backlog"):
        file_remote_ticket(board, bad)
    with pytest.raises(ValueError, match="title"):
        file_remote_ticket(board, {"ticket": {}})


def test_actions_flag_reorder_comment_and_move():
    board = MemoryBoard([
        {"id": "A", "title": "one", "state": "triage", "list": "Triage", "order": 2.0},
        {"id": "B", "title": "two", "state": "triage", "list": "Triage", "order": 3.0},
    ])
    flagged = apply_fleet_action(board, {"kind": "ticket.flag", "ticket_id": "B",
                                         "payload": {"important": True},
                                         "actor": {"id": "priya"}})
    assert flagged["status"] == "applied"
    assert board.get("B")["important"] is True
    assert board.get("B")["order"] < board.get("A")["order"]  # pinned to the top

    moved = apply_fleet_action(board, {"kind": "ticket.move", "ticket_id": "B",
                                       "payload": {"to_list": "Queued", "state": "queued"}})
    assert moved["status"] == "rejected"  # no queue grant by default
    moved = apply_fleet_action(board, {"kind": "ticket.move", "ticket_id": "B",
                                       "payload": {"to_list": "Queued", "state": "queued"}},
                               allow_queue=True)
    assert moved["status"] == "applied"
    assert board.get("B")["state"] == "queued"
    trail_events = [row.get("event") for row in board.get("B")["trail"]]
    assert trail_events[-2:] == ["move", "fleet.action"]

    # The grant covers moves INTO the queue. A shelf destination that merely
    # needs the neutral "queued" state to clear a derived lane is not gated:
    # Triage → Backlog must work without ticket.queue.
    board.add({"id": "C", "title": "three", "state": "triage", "list": "Triage"})
    shelf = apply_fleet_action(board, {"kind": "ticket.move", "ticket_id": "C",
                                       "payload": {"to_list": "Backlog", "to_state": "queued"}})
    assert shelf["status"] == "applied"
    assert board.get("C")["list"] == "Backlog"
    # A bare state move with no shelf target stays gated (conservative).
    bare = apply_fleet_action(board, {"kind": "ticket.move", "ticket_id": "C",
                                      "payload": {"to_state": "queued"}})
    assert bare["status"] == "rejected"


# -- the served factory surface ----------------------------------------------------

@pytest.fixture()
def board_server(tmp_path):
    board = MemoryBoard([{"id": "T1", "title": "Widget", "state": "queued",
                          "list": "Queued", "status": "Ready", "labels": ["go"]}])
    config = BoardConfig(tmp_path / "config.json")
    server = BoardServer(board, config=config, password="boardpw", fleet_token="ffk_test_secret",
                         fleet_config={"id": "backend", "system": "backend"})
    url = server.start("127.0.0.1", 0)
    yield server, board, url
    server.stop()


def test_factory_fleet_endpoints_and_key_auth(board_server):
    server, board, url = board_server
    with pytest.raises(FleetError) as caught:
        RemoteFactory(url).info()
    assert caught.value.status in (401, 403)

    remote = RemoteFactory(url, "ffk_test_secret")
    info = remote.info()
    assert info["factory_ref"] == "circuitflow:backend"
    assert info["lane_counts"]["total"] == 1
    assert remote.ticket("T1")["title"] == "Widget"
    with pytest.raises(FleetError) as caught:
        remote.ticket("NOPE")
    assert caught.value.status == 404

    filed = remote.file_ticket(_message())
    assert filed["deduped"] is False
    assert board.get(filed["ticket_id"])["list"] == "Backlog"
    again = remote.file_ticket(_message())
    assert again["deduped"] is True and again["ticket_id"] == filed["ticket_id"]

    result = remote.action({"action_id": "act-1", "kind": "ticket.flag", "ticket_id": "T1",
                            "payload": {"important": True}, "actor": {"id": "priya"}})
    assert result["status"] == "applied"
    assert board.get("T1")["important"] is True
    dup = remote.action({"action_id": "act-1", "kind": "ticket.flag", "ticket_id": "T1",
                         "payload": {"important": True}, "actor": {"id": "priya"}})
    assert dup.get("deduped") is True


def test_healthz_is_open_for_probes(board_server):
    _server, _board, url = board_server
    with urllib.request.urlopen(url + "/healthz", timeout=5) as response:
        assert json.loads(response.read()) == {"ok": True}


# -- the plant: fleet identity, events, cross-factory claim gate ---------------------

def _plant(board, tmp_path, fid, **fleet_extra):
    fleet = {"id": fid, "system": fid}
    fleet.update(fleet_extra)
    return factory(board=board, project=str(tmp_path), queue={"status": "Ready", "label": "go"},
                   lanes=1, pipeline=[_complete], fleet=fleet)


def _serve(plant, **kwargs):
    stop = threading.Event()
    kwargs.setdefault("poll_interval", 0.02)
    kwargs.setdefault("port", 0)
    kwargs.setdefault("board_ui", True)
    thread = threading.Thread(target=lambda: plant.serve(stop_event=stop, **kwargs), daemon=True)
    thread.start()
    assert wait_for(lambda: plant.board_url is not None)
    return stop, thread


def test_factory_events_and_release_report(tmp_path):
    board = MemoryBoard([{"id": "T1", "title": "Widget", "state": "queued", "list": "Queued",
                          "status": "Ready", "labels": ["go"]}])
    plant = _plant(board, tmp_path, "backend")
    stop, thread = _serve(plant)
    try:
        assert wait_for(lambda: board.get("T1")["state"] == "done")
        plant.report_release("pr_opened", release_train="2026.12", pr_url="https://example/pr/1")
        remote = RemoteFactory(plant.board_url)
        events = remote.events(0)["events"]
        kinds = [e["kind"] for e in events]
        assert "ticket.claimed" in kinds and "ticket.done" in kinds
        release = [e for e in events if e["kind"] == "release.pr_opened"][0]
        assert release["release_train"] == "2026.12"
        assert release["artifacts"]["pr_url"] == "https://example/pr/1"
        assert plant.describe()["fleet"]["id"] == "backend"
    finally:
        stop.set(); thread.join(timeout=10)


def test_cross_factory_depends_on_gates_the_claim(tmp_path, monkeypatch):
    peer = MemoryBoard([{"id": "API-1", "title": "API", "state": "queued", "list": "Queued"}])
    peer_server = BoardServer(peer, fleet_token="peer-key", fleet_config={"id": "backend"})
    peer_url = peer_server.start("127.0.0.1", 0)
    monkeypatch.setenv("PEER_TOKEN", "peer-key")
    try:
        mine = MemoryBoard([{"id": "M1", "title": "Client", "state": "queued", "list": "Queued",
                             "status": "Ready", "labels": ["go"],
                             "depends_on": [{"factory_ref": "circuitflow:backend", "ticket_id": "API-1"}]}])
        plant = _plant(mine, tmp_path, "mobile",
                       peers=[{"id": "backend", "url": peer_url, "token_env": "PEER_TOKEN"}])
        assert plant._cross_deps_met(mine.get("M1")) is False
        peer.update("API-1", state="done")
        plant._cross_dep_cache.clear()
        assert plant._cross_deps_met(mine.get("M1")) is True
    finally:
        peer_server.stop()


# -- the Fleet Manager ----------------------------------------------------------------

def test_fleet_manager_enroll_poll_and_flow_handoff(tmp_path):
    manager = FleetManager(store_path=tmp_path / "fleet.db",
                           flow={"edges": [{"from": "backend", "to": "mobile",
                                              "kind": "hands_off_to", "on": "release.*"}]})
    issued = manager.issue_key("backend")["token"]
    mobile_issued = manager.issue_key("mobile")["token"]

    backend_board = MemoryBoard()
    plant_b = _plant(backend_board, tmp_path / "b", "backend")
    stop_b, thread_b = _serve(plant_b, fleet_token=issued)
    mobile_board = MemoryBoard()
    plant_m = _plant(mobile_board, tmp_path / "m", "mobile")
    stop_m, thread_m = _serve(plant_m, fleet_token=mobile_issued)
    try:
        # Register both by probing with their own keys (the Fleet Manager
        # holds no human logins to either factory).
        manager.register_server(plant_b.board_url, issued)
        manager.register_server(plant_m.board_url, mobile_issued)

        plant_b.report_release("pr_opened", release_train="2026.12",
                               pr_url="https://example/pr/9")
        summary = manager.sync_once()
        assert summary["events"] >= 1

        snapshot = manager.snapshot()
        refs = {f["factory_ref"] for f in snapshot["factories"]}
        assert refs == {"circuitflow:backend", "circuitflow:mobile"}
        # The flow filed the follow-up into Mobile's Backlog, deduped on replay.
        assert wait_for(lambda: any(t.get("fleet", {}).get("from_ref") == "circuitflow:backend"
                                    for t in mobile_board.list()))
        filed = [t for t in mobile_board.list() if t.get("fleet")][0]
        assert filed["list"] == "Backlog"
        manager.sync_once()
        assert len([t for t in mobile_board.list() if t.get("fleet")]) == 1

        # A Fleet Manager action travels back over Mobile's own key.
        operator = plant_m._fleet_descriptor(plant_m.board_url)
        action = manager.create_action("circuitflow:mobile", "ticket.flag", filed["id"],
                                       {"important": True}, actor={"id": "priya"})
        assert action["status"] == "applied"
        assert mobile_board.get(filed["id"])["important"] is True
    finally:
        stop_b.set(); stop_m.set()
        thread_b.join(timeout=10); thread_m.join(timeout=10)


def test_fleet_manager_ui_and_connect_handshake(tmp_path):
    manager = FleetManager(store_path=tmp_path / "fleet.db")
    issued = manager.issue_key("backend")
    fleet_url = manager.serve_ui(port=0, block=False, poll_interval=3600)
    board = MemoryBoard()
    config = BoardConfig(tmp_path / "board-config.json")
    server = BoardServer(board, config=config, fleet_config={"id": "backend", "system": "backend"})
    factory_url = server.start("127.0.0.1", 0)
    try:
        req = urllib.request.Request(
            factory_url + "/api/fleet/connect",
            data=json.dumps({"manager_url": fleet_url, "key": issued["token"]}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=5) as response:
            enrolled = json.loads(response.read())
        assert enrolled["ok"] is True
        assert enrolled["factory_ref"] == "circuitflow:backend"
        saved = config.reload()
        assert saved["fleetFactoryRef"] == "circuitflow:backend"
        credential = tmp_path / "fleet-credential.json"
        assert credential.is_file()
        assert json.loads(credential.read_text())["token"] == issued["token"]

        # The Fleet Manager now reads this factory back with the same key.
        summary = manager.sync_once()
        assert summary["factories"] == 1 and not summary["unreachable"]
        # The console is one client-rendered shell over the JSON API: every
        # route serves the same data-free document, and the snapshot carries
        # the fleet.
        with urllib.request.urlopen(fleet_url + "/", timeout=5) as response:
            page = response.read().decode()
        assert "Fleet Manager" in page and "id='app'" in page
        assert "/assets/fleet/app.js" in page and "/assets/fleet/app.css" in page
        for route in ("/attention", "/board", "/specs", "/master", "/releases",
                      "/factories", "/messages", "/activity", "/keys"):
            with urllib.request.urlopen(fleet_url + route, timeout=5) as response:
                assert response.status == 200
                assert "id='app'" in response.read().decode(), route

        with urllib.request.urlopen(fleet_url + "/api/fleet/snapshot", timeout=5) as response:
            snap = json.loads(response.read())
        assert [f["factory_ref"] for f in snap["factories"]] == ["circuitflow:backend"]

        # The shipped client is the real UX: no blocking prompt() dialogs and
        # no full-page reloads anywhere in it.
        with urllib.request.urlopen(fleet_url + "/assets/fleet/app.js", timeout=5) as response:
            app_js = response.read().decode()
        assert "prompt(" not in app_js and "location.reload" not in app_js
        assert "confirmDlg" in app_js and "toast" in app_js
        with urllib.request.urlopen(fleet_url + "/assets/fleet/app.css", timeout=5) as response:
            assert response.status == 200 and len(response.read()) > 1000

        # Login form is server-rendered (it exists before any session).
        with urllib.request.urlopen(fleet_url + "/login", timeout=5) as response:
            login = response.read().decode()
        assert "password" in login and "/assets/fleet/app.css" in login

        # The factory enable/disable pair is symmetric.
        req = urllib.request.Request(
            fleet_url + "/api/fleet/servers/circuitflow%3Abackend/enable",
            data=b"{}", headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=5) as response:
            assert json.loads(response.read()) == {"ok": True}

        with urllib.request.urlopen(fleet_url + "/healthz", timeout=5) as response:
            assert json.loads(response.read()) == {"ok": True}
    finally:
        server.stop()
        manager.stop()


def test_fleet_store_mirrors_local_backlog_edits(tmp_path):
    store = FleetStore(tmp_path / "fleet.db")
    item = store.mirror_ticket("circuitflow:backend",
                               {"id": "T9", "title": "Local", "state": "queued", "list": "Backlog"})
    assert item["title"] == "Local"
    again = store.mirror_ticket("circuitflow:backend",
                                {"id": "T9", "title": "Renamed locally", "state": "queued", "list": "Backlog"})
    assert again["id"] == item["id"] and again["title"] == "Renamed locally"
    # In-flight factory work is not shelf stock: never mirrored as backlog.
    assert store.mirror_ticket("circuitflow:backend",
                               {"id": "T10", "title": "Running", "state": "in-flight", "list": "in-flight"}) is None
    store.close()


def test_strict_backlog_mode_refuses_local_moves_while_disconnected(tmp_path):
    board = MemoryBoard([{"id": "F1", "title": "Fleet filed", "state": "queued", "list": "Backlog",
                          "fleet": {"from_ref": "fleet-manager", "external_id": "BL-1"}}])
    config = BoardConfig(tmp_path / "c.json")
    config.save({"fleetBacklogMode": "strict"})
    server = BoardServer(board, config=config)
    with pytest.raises(ValueError, match="strict backlog mode"):
        server.move_to_column("F1", "queued")
    config.save({"fleetBacklogMode": "cached"})
    moved = server.move_to_column("F1", "queued")
    assert moved["state"] == "queued"


def test_postgres_fleet_store_roundtrip():
    import os
    dsn = os.environ.get("CIRCUITFLOW_TEST_PG_DSN")
    if not dsn:
        pytest.skip("set CIRCUITFLOW_TEST_PG_DSN to run the Postgres FleetStore test")
    store = FleetStore(dsn)
    try:
        issued = store.issue_key("backend")
        assert store.key_by_token(issued["token"])["factory_id"] == "backend"
        event = {"event_id": "pg-e1", "seq": 1, "kind": "ticket.done", "ticket_id": "T1"}
        assert store.add_event("circuitflow:backend", event) is True
        assert store.add_event("circuitflow:backend", event) is False  # deduped
        assert store.add_message("circuitflow:backend", "T1", "priya", "hi")["id"]
    finally:
        store.close()


def test_move_pin_to_top_actually_applies_order():
    board = MemoryBoard([
        {"id": "A", "title": "one", "state": "triage", "list": "Triage", "order": 5.0},
        {"id": "B", "title": "two", "state": "triage", "list": "Triage", "order": 9.0},
    ])
    result = apply_fleet_action(board, {"kind": "ticket.move", "ticket_id": "B",
                                        "payload": {"to_list": "Queued", "state": "queued", "pin_to_top": True}},
                                allow_queue=True)
    assert result["status"] == "applied"
    assert board.get("B")["order"] < 5.0
    assert board.get("B")["state"] == "queued"


def test_fleet_manager_refuses_unauthenticated_nonloopback_bind(tmp_path):
    manager = FleetManager(store_path=tmp_path / "fleet.db")
    with pytest.raises(Exception, match="unauthenticated"):
        manager.serve_ui(host="0.0.0.0", port=0, block=False)
    manager.stop()


def test_factory_keys_encrypted_at_rest_when_key_configured(tmp_path, monkeypatch):
    monkeypatch.setenv("CIRCUITFLOW_FLEET_ENCRYPTION_KEY", "test-master-key")
    manager = FleetManager(store_path=tmp_path / "fleet.db")
    issued = manager.issue_key("backend")
    row = manager.store._one("SELECT token_secret FROM keys WHERE key_id=?", (issued["key_id"],))
    assert row["token_secret"].startswith("enc:v1:")
    assert issued["token"] not in row["token_secret"]
    found = manager.store.key_by_token(issued["token"])
    assert found["key_id"] == issued["key_id"]
    manager.stop()


def test_board_config_save_rereads_before_merge(tmp_path):
    path = tmp_path / "config.json"
    first = BoardConfig(path)
    second = BoardConfig(path)
    first.save({"a": 1})
    second.save({"b": 2})  # stale instance must not clobber `a`
    merged = BoardConfig(path).all()
    assert merged["a"] == 1 and merged["b"] == 2


def test_ticket_update_action_and_backlog_assign(tmp_path):
    board = MemoryBoard([{"id": "T1", "title": "Old", "state": "queued", "list": "Backlog"}])
    result = apply_fleet_action(board, {"kind": "ticket.update", "ticket_id": "T1",
                                        "payload": {"title": "New", "notes": "details"}})
    assert result["status"] == "applied"
    assert board.get("T1")["title"] == "New" and board.get("T1")["notes"] == "details"

    manager = FleetManager(store_path=tmp_path / "fleet.db")
    item = manager.create_backlog("circuitflow:backend", "Thing", "notes", deliver=False)
    updated = manager.update_backlog(item["id"], "Thing v2", "better notes")
    assert updated["title"] == "Thing v2"
    assigned = manager.assign_backlog(item["id"], "circuitflow:mobile")
    assert assigned["factory_ref"] == "circuitflow:mobile"
    manager.stop()


def test_notify_fleet_station_reports_event(monkeypatch):
    from circuitflow.fleet import notify_fleet_station
    sent = {}

    class FakeRemote:
        def __init__(self, url, token=None, **kw):
            sent["url"] = url
            sent["token"] = token

        def report_events(self, events):
            sent["events"] = events
            return {"ingested": len(events)}

    monkeypatch.setenv("CIRCUITFLOW_FLEET_URL", "http://fleet.example:8100")
    monkeypatch.setenv("CIRCUITFLOW_FLEET_TOKEN", "ffk_x")
    monkeypatch.setattr("circuitflow.fleet.RemoteFactory", FakeRemote)
    station = notify_fleet_station("circuitflow:backend")
    result = station({"id": "T1", "release_train": "2026.12", "artifacts": {"pr_url": "https://x/pr/1"}})
    assert result["exit"] == "complete"
    event = sent["events"][0]
    assert event["kind"] == "release.pr_opened" and event["factory_ref"] == "circuitflow:backend"
    assert event["release_train"] == "2026.12"

    monkeypatch.delenv("CIRCUITFLOW_FLEET_URL")
    skipped = station({})
    assert "skipped" in skipped["summary"]


def test_superfactory_master_board_lifecycle(tmp_path):
    manager = FleetManager(store_path=tmp_path / "fleet.db",
                           flow={"edges": [{"from": "backend", "to": "ios", "kind": "hands_off_to", "on": "release.*"}]})
    # The downstream filing the flow would create, still walking.
    item = manager.create_backlog("circuitflow:ios", "backend release ready (2026.12)", "{}", deliver=False)
    manager.store.set_meta("backlog_train:%s" % item["id"], "2026.12")
    manager.store.set_backlog_ticket(item["id"], "T-1")
    manager.ingest_event("circuitflow:backend",
                         {"event_id": "rel-1", "seq": 1, "kind": "release.pr_opened", "release_train": "2026.12"})
    manager._advance_superfactory()
    board = manager.store.list_board_tickets()
    assert len(board) == 1 and board[0]["list"] == "in-flight"
    assert "2026.12" in board[0]["title"]
    # Downstream mirrors back done -> the master ticket reaches the gate.
    manager.store.mirror_ticket("circuitflow:ios", {
        "id": "T-1", "title": "backend release ready (2026.12)", "state": "done", "list": "done",
        "fleet": {"from_ref": "fleet-manager", "external_id": item["id"]}})
    manager._advance_superfactory()
    board = manager.store.list_board_tickets()
    assert board[0]["list"] == "review"
    # The manager works its own board: gate -> Done.
    moved = manager.store.move_board_ticket(board[0]["id"], "done", "done", "manager approved")
    assert moved["list"] == "done"
    manager.stop()


def test_master_board_crud(tmp_path):
    store = FleetStore(tmp_path / "fleet.db")
    spec = store.create_board_ticket("New spec", "spec", "specs")
    assert spec["list"] == "specs" and spec["kind"] == "spec"
    updated = store.update_board_ticket(spec["id"], title="Renamed spec", notes="details")
    assert updated["title"] == "Renamed spec"
    moved = store.move_board_ticket(spec["id"], "backlog", "queued")
    assert moved["list"] == "backlog" and moved["state"] == "queued"
    assert any(r["event"] == "move" for r in moved["trail"])
    store.close()


def test_mirror_keeps_fm_title_for_fm_originated_work(tmp_path):
    manager = FleetManager(store_path=tmp_path / "fleet.db")
    item = manager.create_backlog("circuitflow:ios", "Centre title", "centre notes", deliver=False)
    manager.store.set_backlog_ticket(item["id"], "T-9")
    mirrored = manager.store.mirror_ticket("circuitflow:ios", {
        "id": "T-9", "title": "Local overwrite attempt", "notes": "local words",
        "state": "done", "list": "done",
        "fleet": {"from_ref": "fleet-manager", "external_id": item["id"]}})
    assert mirrored["title"] == "Centre title"      # FM-owned fields win
    assert mirrored["status"] == "done"             # lifecycle mirrors back
    manager.stop()


def test_fleet_manager_oidc_bearer_roles(tmp_path, monkeypatch):
    manager = FleetManager(store_path=tmp_path / "fleet.db",
                           oidc={"issuer": "https://idp.example", "audience": "fleet"})
    manager.oidc_claims = lambda token: {"sub": "priya", "role": "operator"} if token == "good-token" else None
    server = FleetServer(manager, "127.0.0.1", 0, poll_interval=3600)
    url = server.start()
    try:
        with pytest.raises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(url + "/api/fleet/snapshot", timeout=5)
        assert caught.value.code == 401
        req = urllib.request.Request(url + "/api/fleet/snapshot",
                                     headers={"Authorization": "Bearer good-token"})
        with urllib.request.urlopen(req, timeout=5) as response:
            assert json.loads(response.read())["protocol"] == 1
    finally:
        server.stop()
        manager.stop()


def test_lane_ensure_action_adds_custom_lane(tmp_path):
    board = MemoryBoard()
    config = BoardConfig(tmp_path / "config.json")
    server = BoardServer(board, config=config)
    url = server.start("127.0.0.1", 0)
    try:
        result = RemoteFactory(url).action({"action_id": "lane-1", "kind": "lane.ensure",
                                            "payload": {"name": "2026.12"}})
        assert result["status"] == "applied"
        assert "2026.12" in server.config.reload()["customLists"]
    finally:
        server.stop()


def _qa_manager(tmp_path):
    manager = FleetManager(store_path=tmp_path / "fleet.db",
                           flow={"edges": [{"from": "backend", "to": "qa",
                                            "kind": "hands_off_to", "on": "release.*"}]})
    manager.store.upsert_factory({"factory_ref": "circuitflow:qa", "factory_id": "qa",
                                  "execution": "qa", "base_url": "http://qa.invalid",
                                  "scopes": list(DEFAULT_SCOPES := __import__("circuitflow.fleet", fromlist=["DEFAULT_SCOPES"]).DEFAULT_SCOPES)})
    epic = manager.store.create_epic("Checkout overhaul", train="2026.12", description="d", acceptance="a")
    manager.store.upsert_slice(epic["id"], "circuitflow:backend", "v3", "2026.12", "building")
    return manager, epic


def test_epic_qa_gate_pass_and_fail_paths(tmp_path):
    manager, epic = _qa_manager(tmp_path)
    manager.ingest_event("circuitflow:backend",
                         {"event_id": "rel-1", "seq": 1, "kind": "release.pr_opened", "release_train": "2026.12"})
    qa_items = [b for b in manager.store.list_backlog() if b["factory_ref"] == "circuitflow:qa"]
    assert len(qa_items) == 1
    epic_now = manager.store.get_epic(epic["id"])
    assert epic_now["slices"][0]["stage"] == "qa"
    # QA passes -> slice integrated.
    manager.store.set_backlog_ticket(qa_items[0]["id"], "T-QA1")
    manager.store.mirror_ticket("circuitflow:qa", {
        "id": "T-QA1", "title": qa_items[0]["title"], "state": "done", "list": "done",
        "fleet": {"from_ref": "circuitflow:backend", "external_id": qa_items[0]["id"]}})
    manager._advance_epics()
    assert manager.store.get_epic(epic["id"])["slices"][0]["stage"] == "integrated"
    manager.stop()

    manager, epic = _qa_manager(tmp_path / "second")
    manager.ingest_event("circuitflow:backend",
                         {"event_id": "rel-1", "seq": 1, "kind": "release.pr_opened", "release_train": "2026.12"})
    qa_items = [b for b in manager.store.list_backlog() if b["factory_ref"] == "circuitflow:qa"]
    manager.store.set_backlog_ticket(qa_items[0]["id"], "T-QA2")
    manager.store.mirror_ticket("circuitflow:qa", {
        "id": "T-QA2", "title": qa_items[0]["title"], "state": "triage", "list": "triage",
        "fleet": {"from_ref": "circuitflow:backend", "external_id": qa_items[0]["id"]}})
    manager._advance_epics()
    assert manager.store.get_epic(epic["id"])["slices"][0]["stage"] == "building"
    defects = [b for b in manager.store.list_backlog()
               if b["factory_ref"] == "circuitflow:backend" and "QA failed" in b["title"]]
    assert len(defects) == 1
    manager.stop()


def test_lane_shape_apply_creates_ensure_actions(tmp_path):
    manager = FleetManager(store_path=tmp_path / "fleet.db")
    shape = manager.store.create_lane_shape("Release lanes", ["2026.12", "QA"])
    result = manager.apply_lane_shape(shape["id"], ["circuitflow:ios"])
    assert [a["kind"] for a in result["actions"]] == ["lane.ensure", "lane.ensure"]
    assert result["actions"][0]["payload"]["name"] == "2026.12"
    manager.stop()


def test_sync_conflict_creates_master_board_ticket(tmp_path):
    manager = FleetManager(store_path=tmp_path / "fleet.db")
    item = manager.create_backlog("circuitflow:ios", "Centre title", "centre notes", deliver=False)
    manager.store.set_backlog_ticket(item["id"], "T-9")
    manager.store.mirror_ticket("circuitflow:ios", {
        "id": "T-9", "title": "Local overwrite", "notes": "local words",
        "state": "queued", "list": "Backlog",
        "fleet": {"from_ref": "fleet-manager", "external_id": item["id"]}})
    conflicts = [b for b in manager.store.list_board_tickets() if b["title"].startswith("Sync conflict")]
    assert len(conflicts) == 1 and conflicts[0]["list"] == "triage"
    # Same local text again: no duplicate conflict ticket.
    manager.store.mirror_ticket("circuitflow:ios", {
        "id": "T-9", "title": "Local overwrite", "notes": "local words",
        "state": "queued", "list": "Backlog",
        "fleet": {"from_ref": "fleet-manager", "external_id": item["id"]}})
    assert len([b for b in manager.store.list_board_tickets() if b["title"].startswith("Sync conflict")]) == 1
    manager.stop()


def test_fleet_stream_sse_first_frame(tmp_path):
    manager = FleetManager(store_path=tmp_path / "fleet.db")
    server = FleetServer(manager, "127.0.0.1", 0, poll_interval=3600)
    url = server.start()
    try:
        with urllib.request.urlopen(url + "/api/fleet/stream", timeout=10) as response:
            assert "text/event-stream" in (response.headers.get("Content-Type") or "")
            # No frame on connect (that caused a reload loop / flicker);
            # a frame arrives only when the summary actually changes. The
            # trigger ticket can land before or after the stream's baseline
            # snapshot — on a slow runner the baseline may already include
            # it — so keep firing board changes until a frame arrives.
            frame = None
            for attempt in range(4):
                manager.store.create_board_ticket("Trigger%d" % attempt, "ticket", "backlog")
                try:
                    line = response.readline().decode("utf-8", "replace")
                except TimeoutError:
                    continue
                if line.startswith("data: "):
                    frame = line
                    break
            assert frame, "no SSE frame after repeated board changes"
            payload = json.loads(frame[len("data: "):])
            assert payload["board"] >= 1
    finally:
        server.stop()
        manager.stop()


# -- relationships: cross-factory review, deploy targets --------------------------

def test_relationship_normalisation_review_lane_and_deploy_targets():
    from circuitflow.fleet import (MANAGER_REF, normalise_relationships,
                                   resolve_deploy_targets, review_lane_name)
    rels = normalise_relationships([
        {"peer": "manager"},                                   # alias -> reserved manager ref
        {"peer": "ios", "kind": "review", "lane": "API review", "deploy": "staging"},
        {"peer": "android", "kind": "handoff"},
        "qa",                                                  # bare string peer
    ])
    assert rels[0] == {"peer": MANAGER_REF, "kind": "review", "on": "done"}
    assert rels[1]["lane"] == "API review" and rels[1]["deploy"] == ["staging"]
    assert rels[2]["kind"] == "handoff" and rels[2]["on"] == ""
    assert rels[3]["peer"] == "circuitflow:qa" and rels[3]["kind"] == "review"
    receiver = {"relationships": rels}
    assert review_lane_name(receiver, "circuitflow:ios") == "API review"
    assert review_lane_name(receiver, "circuitflow:qa") == "Review from qa"
    assert resolve_deploy_targets({"deploy": ["main"]}) == ["main"]
    # An edge-level override on the filed ticket wins over the factory default.
    assert resolve_deploy_targets({"deploy": ["main"]},
                                  {"fleet": {"deploy": ["staging"]}}) == ["staging"]


def test_review_request_action_lands_on_receiver_lane_idempotently():
    board = MemoryBoard()
    action = {"kind": "ticket.review", "actor": {"id": "fleet-manager"},
              "payload": {"from_ref": "circuitflow:backend", "lane": "Review from backend",
                          "origin": {"factory_ref": "circuitflow:backend", "ticket_id": "B-1"},
                          "title": "Backend review: B-1", "deploy": ["staging"]}}
    first = apply_fleet_action(board, action)
    assert first["status"] == "applied" and first["deduped"] is False
    ticket = first["ticket"]
    assert ticket["list"] == "Review from backend"
    assert ticket["fleet"]["origin"] == {"factory_ref": "circuitflow:backend", "ticket_id": "B-1"}
    assert ticket["fleet"]["deploy"] == ["staging"]
    replay = apply_fleet_action(board, action)
    assert replay["deduped"] is True and replay["ticket"]["id"] == ticket["id"]


def test_review_lane_seeding_from_relationships(tmp_path):
    config = BoardConfig(tmp_path / "board-config.json")
    config.save({"fleet": {"id": "ios", "relationships": [
        {"peer": "circuitflow:backend", "kind": "review", "lane": "API review"},
        {"peer": "circuitflow:android", "kind": "review"}]}})
    names = config.ensure_review_lanes()
    assert "API review" in names and "Review from android" in names
    assert config.ensure_review_lanes() == names  # idempotent, no duplicate lanes


def test_review_round_trip_parks_sender_and_grant_releases(tmp_path):
    manager = FleetManager(store_path=tmp_path / "fleet.db")
    backend_issued = manager.issue_key("backend")["token"]
    ios_issued = manager.issue_key("ios")["token"]
    backend_board = MemoryBoard([{"id": "B-1", "title": "Payments retry storm",
                                  "state": "review", "list": "Triage",
                                  "fleet": {"review_pending": "circuitflow:ios"}}])
    plant_b = _plant(backend_board, tmp_path / "b", "backend")
    stop_b, thread_b = _serve(plant_b, fleet_token=backend_issued)
    ios_board = MemoryBoard()
    plant_i = _plant(ios_board, tmp_path / "i", "ios",
                     relationships=[{"peer": "backend", "kind": "review"}])
    stop_i, thread_i = _serve(plant_i, fleet_token=ios_issued)
    try:
        manager.register_server(plant_b.board_url, backend_issued)
        manager.register_server(plant_i.board_url, ios_issued)
        # The sender parks a ticket for external approval and reports it up.
        manager.ingest_event("circuitflow:backend",
                             {"event_id": "ev-1", "kind": "review.requested",
                              "ticket_id": "B-1", "peer": "circuitflow:ios"})
        # The review lands on iOS's seeded lane over iOS's own key.
        assert wait_for(lambda: any(t.get("fleet", {}).get("review") for t in ios_board.list()))
        review_t = [t for t in ios_board.list() if t.get("fleet", {}).get("review")][0]
        assert review_t["list"] == "Review from backend"
        # The receiver's grant (done on the review ticket) syncs back as a
        # grant: the sender's parked ticket becomes done, with provenance.
        ios_board.update(review_t["id"], state="done")
        manager.sync_once()
        assert wait_for(lambda: (backend_board.get("B-1") or {}).get("state") == "done")
        reviews = manager.snapshot()["reviews"]
        assert reviews and reviews[0]["status"] == "granted"
        trail = [str(row.get("text") or "") for row in backend_board.get("B-1")["trail"]]
        assert any("Approved by circuitflow:ios" in t for t in trail)
    finally:
        stop_b.set(); stop_i.set()
        thread_b.join(timeout=10); thread_i.join(timeout=10)


def test_manager_review_lane_grant_releases_sender(tmp_path):
    manager = FleetManager(store_path=tmp_path / "fleet.db")
    backend_issued = manager.issue_key("backend")["token"]
    backend_board = MemoryBoard([{"id": "B-1", "title": "API change",
                                  "state": "review", "list": "Triage",
                                  "fleet": {"review_pending": "fleet:manager"}}])
    plant_b = _plant(backend_board, tmp_path / "b", "backend")
    stop_b, thread_b = _serve(plant_b, fleet_token=backend_issued)
    try:
        manager.register_server(plant_b.board_url, backend_issued)
        manager.ingest_event("circuitflow:backend",
                             {"event_id": "ev-1", "kind": "review.requested",
                              "ticket_id": "B-1", "peer": "manager"})
        lane = [t for t in manager.snapshot()["board"]
                if (t.get("fleet") or {}).get("review")][0]
        assert lane["list"] == "review:backend"
        # Granting done on the manager's review ticket is the approval act.
        manager.move_board_ticket(lane["id"], "done", "done")
        assert wait_for(lambda: (backend_board.get("B-1") or {}).get("state") == "done")
        reviews = manager.snapshot()["reviews"]
        assert reviews and reviews[0]["status"] == "granted"
    finally:
        stop_b.set(); thread_b.join(timeout=10)


def test_generated_review_station_round_trip(tmp_path):
    """The canvas-compiled shape, end to end: a pipeline station that
    exits "review" parks the ticket, reports review.requested up, the
    Fleet Manager routes it to the peer's review lane, and the peer's
    grant releases the parked ticket."""
    from circuitflow.fleet import send_for_review_station
    manager = FleetManager(store_path=tmp_path / "fleet.db")
    backend_issued = manager.issue_key("backend")["token"]
    ios_issued = manager.issue_key("ios")["token"]
    backend_board = MemoryBoard([{"id": "T-1", "title": "Payments retry storm",
                                  "state": "queued", "list": "Queued", "status": "Ready",
                                  "labels": ["go"]}])
    plant_b = factory(board=backend_board, project=str(tmp_path / "b"),
                      queue={"status": "Ready", "label": "go"}, lanes=1,
                      pipeline=[_complete, send_for_review_station("circuitflow:ios")],
                      fleet={"id": "backend", "system": "backend"})
    stop_b, thread_b = _serve(plant_b, fleet_token=backend_issued)
    ios_board = MemoryBoard()
    plant_i = _plant(ios_board, tmp_path / "i", "ios",
                     relationships=[{"peer": "backend", "kind": "review"}])
    stop_i, thread_i = _serve(plant_i, fleet_token=ios_issued)
    try:
        manager.register_server(plant_b.board_url, backend_issued)
        manager.register_server(plant_i.board_url, ios_issued)
        # The serving plant claims and walks T-1: the review station parks it.
        assert wait_for(lambda: (backend_board.get("T-1") or {}).get("state") == "review")
        parked = backend_board.get("T-1") or {}
        assert parked["state"] == "review"
        assert (parked.get("fleet") or {}).get("review_pending") == "circuitflow:ios"
        # The plant reported the request up on its own event log.
        events = plant_b._fleet_events.since(0)["events"]
        requested = [e for e in events if e.get("kind") == "review.requested"]
        assert requested and requested[0]["peer"] == "circuitflow:ios"
        # Feed that event up: the review lands on iOS's seeded lane.
        for event in requested:
            manager.ingest_event("circuitflow:backend", event)
        assert wait_for(lambda: any(t.get("fleet", {}).get("review") for t in ios_board.list()))
        review_t = [t for t in ios_board.list() if t.get("fleet", {}).get("review")][0]
        assert review_t["list"] == "Review from backend"
        # iOS grants: done on the review ticket releases the parked ticket.
        ios_board.update(review_t["id"], state="done")
        manager.sync_once()
        assert wait_for(lambda: (backend_board.get("T-1") or {}).get("state") == "done")
    finally:
        stop_b.set(); stop_i.set()
        thread_b.join(timeout=10); thread_i.join(timeout=10)
