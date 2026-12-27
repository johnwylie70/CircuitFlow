"""Named queues: leases, retries, dead-letter, hooks, sources, workers."""

from __future__ import annotations

import os
import uuid

import json
import threading
import time
import types

import pytest

from circuitflow import Queue, flow, worker
from circuitflow.queues import (MemoryQueueBackend, SqliteQueueBackend,
                                find_workers, process_one, run_workers)


def test_named_queues_are_isolated_and_claim_once():
    q1 = Queue("alpha", backend="memory")
    q2 = Queue("beta", backend="memory")
    first = q1.put({"n": 1})
    q2.put({"n": 2})
    q1.put({"n": 3})
    claimed = q1.claim()
    assert claimed["id"] == first
    assert claimed["item"] == {"n": 1}
    assert claimed["state"] == "leased"
    # claimed items are not handed out twice
    second = q1.claim()
    assert second["item"] == {"n": 3}
    assert q1.claim() is None
    assert q2.claim()["item"] == {"n": 2}


def test_priority_and_delay():
    q = Queue("work", backend="memory")
    low = q.put({"p": "low"})
    high = q.put({"p": "high"}, priority=10)
    delayed = q.put({"p": "later"}, priority=99, delay=60)
    assert q.claim()["id"] == high
    assert q.claim()["id"] == low
    assert q.claim() is None
    assert q.get(delayed)["state"] == "queued"


def test_key_dedupes_puts():
    q = Queue("dedupe", backend="memory")
    a = q.put({"id": 1}, key="invoice:1")
    b = q.put({"id": 1}, key="invoice:1")
    assert a == b
    assert len(q.list()) == 1


def test_complete_and_result_and_retry():
    q = Queue("ops", backend="memory")
    item_id = q.put({"x": 1})
    claimed = q.claim()
    assert q.complete(item_id, {"ok": True}, worker_id=claimed["leasedBy"])["state"] == "done"
    done = q.get(item_id)
    assert done["state"] == "done" and done["result"] == {"ok": True}
    assert q.claim() is None
    # retrying a finished item requeues it with a fresh attempt budget
    requeued = q.retry(item_id)
    assert requeued["state"] == "queued" and requeued["attempts"] == 0


def test_pause_resume():
    q = Queue("pausable", backend="memory")
    q.put({"x": 1})
    q.pause()
    assert q.paused() is True and q.claim() is None
    q.resume()
    assert q.claim() is not None


def test_lease_expiry_reap_retries_then_dead_and_fires_hook():
    seen = []
    q = Queue("leases", backend=MemoryQueueBackend(), retries=1,
              lease_seconds=0.01, backoff_seconds=0, on_fail=seen.append)
    item_id = q.put({"x": 1})
    first = q.claim()
    assert first["id"] == item_id and first["attempts"] == 1
    # before expiry: nothing to reap
    assert q.reap() == []
    time.sleep(0.02)
    # after expiry (attempt 1 <= 1 retry): back to failed/claimable
    changed = q.reap()
    assert changed[0]["state"] == "failed"
    assert q.claim()["attempts"] == 2
    # after second expiry: attempts 2 > 1 -> dead + hook
    time.sleep(0.02)
    changed = q.reap()
    assert changed[0]["state"] == "dead"
    assert seen and seen[0]["id"] == item_id and seen[0]["state"] == "dead"


def test_heartbeat_extends_lease():
    q = Queue("hb", backend="memory", lease_seconds=10)
    q.put({"x": 1})
    claimed = q.claim()
    before = claimed["leaseExpiresAt"]
    time.sleep(0.01)
    updated = q.heartbeat(claimed["id"], worker_id=claimed["leasedBy"], lease_seconds=60)
    assert updated["leaseExpiresAt"] > before
    # wrong owner cannot complete
    assert q.complete(claimed["id"], result=1, worker_id="someone-else") is None
    assert q.complete(claimed["id"], result={"ok": 1}, worker_id=claimed["leasedBy"]) is not None


def test_fail_retries_with_backoff_then_dead():
    seen = []
    q = Queue("retry", backend="memory", retries=2, backoff_seconds=0.05,
              on_fail=seen.append)
    item_id = q.put({"x": 1})
    e1 = q.claim()
    out = q.fail(item_id, "boom", worker_id=e1["leasedBy"])
    assert out["state"] == "failed" and out["error"] == "boom"
    assert out["availableAt"] > time.time()
    # still in backoff: not claimable
    assert q.claim() is None
    # make it due without waiting
    q._get_backend()._rows[0]["available_at"] = time.time() - 1
    e2 = q.claim()
    assert e2["attempts"] == 2
    out = q.fail(item_id, "boom2", worker_id=e2["leasedBy"])
    assert out["state"] == "failed"
    q._get_backend()._rows[0]["available_at"] = time.time() - 1
    e3 = q.claim()
    assert e3["attempts"] == 3
    out = q.fail(item_id, "boom3", worker_id=e3["leasedBy"])
    assert out["state"] == "dead"
    assert len(seen) == 1 and seen[0]["error"] == "boom3"
    assert q.claim() is None


def test_concurrency_and_rate_limits():
    q = Queue("limited", backend="memory", concurrency=1)
    q.put({"n": 1})
    q.put({"n": 2})
    first = q.claim()
    assert first is not None
    assert q.claim() is None  # concurrency slot held
    q.complete(first["id"], result=True, worker_id=first["leasedBy"])
    assert q.claim() is not None

    r = Queue("rated", backend="memory", rate_limit=2)
    for i in range(4):
        r.put({"n": i})
    a = r.claim()
    b = r.claim()
    assert a and b and r.claim() is None


def test_sqlite_persists_across_instances_and_is_claimed_once(tmp_path):
    path = str(tmp_path / "queues.db")
    q = Queue("shared", backend="sqlite", path=path)
    ids = [q.put({"n": i}) for i in range(20)]
    assert len(ids) == 20

    other = Queue("shared", backend="sqlite", path=path)
    claimed = []
    lock = threading.Lock()

    def drain(queue):
        while True:
            item = queue.claim(worker_id="w-%s" % threading.get_ident())
            if item is None:
                return
            with lock:
                claimed.append(item["id"])
            queue.complete(item["id"], result=item["item"], worker_id=item["leasedBy"])

    threads = [threading.Thread(target=drain, args=(Queue("shared", backend="sqlite", path=path),))
               for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(claimed) == sorted(ids)
    assert other.stats()["done"] == 20
    # reopen sees the same done items
    reopened = Queue("shared", backend="sqlite", path=path)
    assert reopened.stats()["done"] == 20
    assert reopened.get(ids[0])["result"] == {"n": 0}


def test_sqlite_lease_reap_retry_dead(tmp_path):
    path = str(tmp_path / "q.db")
    q = Queue("sql", backend="sqlite", path=path, retries=0, lease_seconds=5,
              backoff_seconds=0)
    item_id = q.put({"x": 1})
    q.claim(lease_seconds=5)
    changed = q.reap(now=time.time() + 10)
    assert changed[0]["state"] == "dead"
    assert q.get(item_id)["state"] == "dead"


def test_on_fail_message_descriptor_and_env(monkeypatch):
    sent = {}

    def fake_send(text, **kwargs):
        sent.update({"text": text, **kwargs})
        return {"ok": True}

    import circuitflow.notify as notify
    monkeypatch.setattr(notify, "send", fake_send)
    monkeypatch.setenv("OPS_WEBHOOK", "https://hooks.example/ops")
    q = Queue("sink", backend="memory", on_fail={
        "kind": "message", "label": "Ops alerts", "channel": "slack",
        "webhookUrl": "{{env.OPS_WEBHOOK}}"})
    q.put({"id": 7})
    c = q.claim()
    q.fail(c["id"], "boom", worker_id=c["leasedBy"])
    assert sent["channel"] == "slack"
    assert sent["webhook_url"] == "https://hooks.example/ops"
    assert "Queue sink item" in sent["text"] and "boom" in sent["text"]


def test_process_one_runs_and_traces(tmp_path):
    q = Queue("proc", backend="memory")
    q.put({"ticket": 7})

    @flow
    def handle(item: dict) -> dict:
        return {"ticket": item["ticket"], "ok": True}

    done = process_one(q, handle)
    assert done["state"] == "done"
    assert done["result"] == {"ticket": 7, "ok": True}
    assert process_one(q, handle) is None


def test_process_one_failure_retries_then_dies():
    calls = []
    q = Queue("errors", backend="memory", retries=1, backoff_seconds=0)
    q.put({"x": 1})

    def broken(item):
        calls.append(item)
        raise ValueError("boom")

    first = process_one(q, broken)
    assert first["state"] == "failed"
    second = process_one(q, broken)
    assert second["state"] == "dead"
    assert len(calls) == 2
    assert "ValueError: boom" in second["error"]


def test_process_one_heartbeats_long_handler():
    q = Queue("long", backend="memory", lease_seconds=0.15)
    q.put({"x": 1})
    started = time.time()

    def slow(item):
        time.sleep(0.5)
        return "done"

    out = process_one(q, slow)
    assert out["state"] == "done"
    assert time.time() - started >= 0.5
    # lease was renewed while running — no reap needed / dead
    assert q.reap() == []


def test_worker_decorator_and_run_workers_once():
    calls = []

    module = types.ModuleType("qf")
    module.__file__ = __file__
    inbox = Queue("jobs", backend="memory")
    module.inbox = inbox

    @worker(queue="jobs", lanes=2)
    @flow
    def run_job(item: dict) -> dict:
        calls.append(item["n"])
        return {"n": item["n"] * 2}

    run_job.__module__ = "qf"
    module.run_job = run_job
    inbox.put({"n": 1})
    inbox.put({"n": 2})

    found = find_workers(module)
    assert [w["name"] for w in found] == ["run_job"]
    assert found[0]["spec"] == {"queue": "jobs", "lanes": 2}

    summary = run_workers(module, once=True)
    assert sorted(calls) == [1, 2]
    assert summary["processed"] == 2 and summary["done"] == 2
    assert inbox.stats()["done"] == 2


def test_database_source_polls_rows_into_queue(tmp_path):
    import sqlite3

    db = str(tmp_path / "src.db")
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE invoices (id INTEGER PRIMARY KEY, total REAL)")
    conn.executemany("INSERT INTO invoices (id, total) VALUES (?, ?)", [(1, 10.0), (2, 20.0)])
    conn.commit()
    conn.close()

    q = Queue("src", backend="memory", sources=[{
        "kind": "database", "label": "Unpaid invoices", "backend": "sqlite",
        "file": db, "sql": "SELECT id, total FROM invoices ORDER BY id",
        "every": 60, "key": "invoice:{id}",
    }])
    out = q.poll_sources()
    assert out["queued"] == 2 and out["sources"] == 1
    first, second = q.claim(), q.claim()
    assert first["item"] == {"id": 1, "total": 10.0}
    assert first["key"] == "invoice:1"
    # second poll within `every` is skipped; forcing re-polls but keys dedupe
    assert q.poll_sources()["sources"] == 0
    forced = q.poll_sources(force=True)
    assert forced["sources"] == 1
    assert q.stats()["queued"] == 0  # both items exist and are leased/current
    assert q.get(first["id"])["key"] == "invoice:1"


def test_schedule_source_polls_once_per_interval():
    q = Queue("tick", backend="memory", sources=[{
        "kind": "start", "label": "Every minute", "nodeType": "schedule",
        "every": 60, "payload": {"tick": True},
    }])
    assert q.poll_sources(now=1000)["queued"] == 1
    assert q.poll_sources(now=1010)["sources"] == 0
    assert q.poll_sources(now=1061)["queued"] == 1
    assert q.claim()["item"] == {"tick": True}


def test_cli_queue_once(tmp_path, monkeypatch, capsys):
    from circuitflow.__main__ import main

    flow_file = tmp_path / "flow.py"
    flow_file.write_text(
        "from circuitflow import flow, worker, Queue\n\n"
        "inbox = Queue('cli', backend='sqlite')\n\n"
        "@worker(queue='cli')\n@flow\n"
        "def handle(item):\n"
        "    return {'seen': item['x']}\n",
        encoding="utf-8",
    )
    qdb = str(tmp_path / "queues.db")
    monkeypatch.chdir(tmp_path)
    q = Queue("cli", backend="sqlite", path=qdb)
    q.put({"x": 5})
    q.close()
    assert main(["queue", str(flow_file), "--once", "--queue-db", qdb,
                 "--no-record"]) == 0
    out = capsys.readouterr().out
    assert '"processed": 1' in out
    check = Queue("cli", backend="sqlite", path=qdb)
    done = check.list(state="done")
    assert done and done[0]["result"] == {"seen": 5}
    check.close()


WRITER_GENERATED = '''from circuitflow import flow, agent, http, gather, Queue, worker

invoices = Queue("invoices", backend="sqlite", retries=3, lease_seconds=300, sources=[{"kind": "database", "label": "Unpaid invoices", "backend": "postgres", "sql": "select id, payload from invoices where state = 'new'", "mode": "query", "every": "60"}], on_fail={"kind": "message", "label": "Ops alerts", "channel": "slack", "webhookUrl": "{{env.OPS_SLACK_WEBHOOK}}"})

def handle_invoice_fn(input):
    return {"id": input["id"], "status": "paid"}

@worker(queue="invoices", lanes=4)
@flow
def invoice_demo(input):
    # node: Handle invoice
    handle_invoice = handle_invoice_fn(input)

    # node: Return
    return handle_invoice

@flow
def start(input):
    # node: Queue it
    queue_it = invoices.put(input)

    # node: Return
    return queue_it
'''


def test_writer_generated_queue_file_runs_standalone(tmp_path, monkeypatch):
    """A real `workflowToPython` queue fixture executes against the lib."""
    import importlib.util
    import sys

    monkeypatch.setenv("CIRCUITFLOW_QUEUE_DB", str(tmp_path / "writer-queues.db"))
    path = tmp_path / "generated_queues.py"
    path.write_text(WRITER_GENERATED, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("generated_queues", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["generated_queues"] = mod
    try:
        spec.loader.exec_module(mod)
        assert mod.invoices.name == "invoices"
        assert mod.invoices.retries == 3 and mod.invoices.lease_seconds == 300.0
        # Feeder flow used `invoices.put(input)` and is callable directly.
        assert mod.start({"id": 7, "total": 42.0}) is not None
        item = mod.invoices.list(state="queued")[0]
        assert item["item"] == {"id": 7, "total": 42.0}
        found = find_workers(mod)
        assert [w["name"] for w in found] == ["invoice_demo"]
        assert found[0]["spec"] == {"queue": "invoices", "lanes": 4}
        summary = run_workers(mod, once=True)
        assert summary["processed"] == 1 and summary["done"] == 1
        done = mod.invoices.list(state="done")[0]
        assert done["result"] == {"id": 7, "status": "paid"}
    finally:
        sys.modules.pop("generated_queues", None)


def test_docs_queues_snippet_runs(tmp_path, monkeypatch):
    """The opening `docs/queues.md` snippet works as written."""
    import importlib.util
    import sys

    monkeypatch.setenv("CIRCUITFLOW_QUEUE_DB", str(tmp_path / "docs-queues.db"))
    source = '''from circuitflow import flow, worker, Queue

inbox = Queue("invoices", backend="sqlite", retries=3, lease_seconds=300)


@worker(queue="invoices", lanes=4)
@flow
def handle_invoice(item: dict) -> dict:
    return {"id": item["id"], "status": "paid"}


inbox.put({"id": 7, "total": 42.0}, key="invoice:7")
'''
    path = tmp_path / "docs_snippet.py"
    path.write_text(source, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("docs_snippet", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["docs_snippet"] = mod
    try:
        spec.loader.exec_module(mod)
        summary = run_workers(mod, once=True)
        assert summary["processed"] == 1
        done = mod.inbox.list(state="done")[0]
        assert done["key"] == "invoice:7"
        assert done["result"] == {"id": 7, "status": "paid"}
    finally:
        sys.modules.pop("docs_snippet", None)


def test_on_fail_database_and_http_descriptors(monkeypatch):
    calls = {}

    def fake_execute(sql, params=(), **kwargs):
        calls["db"] = (sql, params, kwargs)
        return {"affected": 1}

    def fake_post(url, **kwargs):
        calls["http"] = (url, kwargs)
        return {"ok": True}

    import circuitflow.database as database
    from circuitflow import nodefns
    monkeypatch.setattr(database, "execute", fake_execute)
    monkeypatch.setattr(nodefns.http, "post", fake_post)

    q = Queue("dbsink", backend="memory", on_fail={
        "kind": "database", "label": "Dead letters", "backend": "sqlite",
        "file": "/tmp/x.db", "sql": "INSERT INTO dead VALUES (?)", "params": ["x"]})
    q.put({"id": 1})
    c = q.claim()
    q.fail(c["id"], "boom", worker_id=c["leasedBy"], )
    # memory queue has retries=0 -> dead + on_fail
    assert calls["db"][0].startswith("INSERT INTO dead")
    assert calls["db"][2]["engine"] == "sqlite"

    h = Queue("httpsink", backend="memory", on_fail={
        "kind": "http", "url": "https://hooks.example/dead", "method": "PUT",
        "body": "{{error}}|{{queue}}"})
    h.put({"id": 2})
    c2 = h.claim()
    h.fail(c2["id"], "boom2", worker_id=c2["leasedBy"])
    assert calls["http"][0] == "https://hooks.example/dead"
    assert calls["http"][1]["method"] == "PUT"
    assert calls["http"][1]["body"] == "boom2|httpsink"


def test_sqlite_concurrent_same_key_put_is_deduplicated(tmp_path):
    path = str(tmp_path / "race.db")
    results = []
    lock = threading.Lock()

    def worker_put(i):
        q = Queue("race", backend="sqlite", path=path)
        item_id = q.put({"n": i}, key="same")
        with lock:
            results.append(item_id)
        q.close()

    threads = [threading.Thread(target=worker_put, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(results)) == 1
    check = Queue("race", backend="sqlite", path=path)
    assert len(check.list()) == 1
    check.close()


@pytest.mark.skipif(not os.environ.get("CIRCUITFLOW_TEST_POSTGRES_DSN"),
                    reason="set CIRCUITFLOW_TEST_POSTGRES_DSN to run the Postgres queue test")
def test_postgres_backend_live(tmp_path):
    q = Queue("pg", backend="postgres", dsn=os.environ["CIRCUITFLOW_TEST_POSTGRES_DSN"],
              retries=1, backoff_seconds=0)
    try:
        key = "pg-%s" % uuid.uuid4().hex
        item_id = q.put({"n": 1}, key=key)
        assert q.put({"n": 2}, key=key) == item_id
        claimed = q.claim()
        assert claimed and claimed["id"] == item_id and claimed["item"] == {"n": 1}
        done = q.complete(item_id, result={"ok": True}, worker_id=claimed["leasedBy"])
        assert done["state"] == "done" and done["result"] == {"ok": True}
        assert q.stats()["done"] >= 1
        q.retry(item_id)
    finally:
        q.close()



def test_serve_queue_route_enqueues_and_returns_202():
    from circuitflow.serve import _normalise_result, queue_route

    q = Queue("hook", backend="memory")
    route = queue_route(q, priority=3)
    result = route({"id": 7, "total": 42.0})
    status, body = _normalise_result(result)
    assert status == 202
    assert body["queue"] == "hook" and body["status"] == "queued"
    assert isinstance(body["id"], str)
    claimed = q.claim()
    assert claimed["id"] == body["id"] and claimed["item"] == {"id": 7, "total": 42.0}
    assert claimed["priority"] == 3


def test_run_workers_only_filter_and_lane_override():
    module = types.ModuleType("multi")
    module.__file__ = __file__
    a = Queue("a", backend="memory")
    b = Queue("b", backend="memory")
    module.a = a
    module.b = b
    seen = []

    @worker(queue="a", lanes=1)
    @flow
    def handle_a(item):
        seen.append("a")
        return item

    @worker(queue="b", lanes=1)
    @flow
    def handle_b(item):
        seen.append("b")
        return item

    handle_a.__module__ = handle_b.__module__ = "multi"
    module.handle_a = handle_a
    module.handle_b = handle_b
    a.put({"x": 1})
    b.put({"x": 2})
    summary = run_workers(module, once=True, only=["b"], lanes=3)
    assert seen == ["b"]
    assert summary["processed"] == 1 and "a" not in summary["queues"]
    assert len(a.list(state="queued")) == 1
    assert len(b.list(state="done")) == 1
    with pytest.raises(ValueError):
        run_workers(module, once=True, lanes=0)


def test_cli_queue_filter(tmp_path, monkeypatch, capsys):
    from circuitflow.__main__ import main

    flow_file = tmp_path / "multi.py"
    flow_file.write_text(
        "from circuitflow import flow, worker, Queue\n\n"
        "a = Queue('alpha', backend='sqlite')\n"
        "b = Queue('beta', backend='sqlite')\n\n"
        "@worker(queue='alpha')\n@flow\n"
        "def handle_a(item):\n    return {'a': item}\n\n"
        "@worker(queue='beta')\n@flow\n"
        "def handle_b(item):\n    return {'b': item}\n",
        encoding="utf-8")
    qdb = str(tmp_path / "multi-queues.db")
    qa = Queue("alpha", backend="sqlite", path=qdb)
    qb = Queue("beta", backend="sqlite", path=qdb)
    qa.put({"n": 1})
    qb.put({"n": 2})
    qa.close()
    qb.close()
    assert main(["queue", str(flow_file), "--once", "--queue", "beta",
                 "--queue-db", qdb, "--no-record"]) == 0
    out = capsys.readouterr().out
    assert '"processed": 1' in out
    check_a = Queue("alpha", backend="sqlite", path=qdb)
    check_b = Queue("beta", backend="sqlite", path=qdb)
    assert len(check_a.list(state="done")) == 0
    assert check_b.list(state="done")[0]["result"] == {"b": {"n": 2}}
    check_a.close()
    check_b.close()


# --- F3: stale_seconds, auto_pause_after, metrics ----------------------------

def test_stale_seconds_reclaims_a_renewed_lease(tmp_path):
    q = Queue("stale", backend="sqlite", db=str(tmp_path / "q.db"),
              stale_seconds=30, retries=0)
    item = q.put({"job": 1})
    env = q.claim(worker_id="w1")
    assert env is not None and env["id"] == item
    # the worker keeps renewing its lease, but has held the item too long
    q.heartbeat(item, worker_id="w1")
    with q._get_backend()._lock, q._get_backend()._conn:
        q._get_backend()._conn.execute(
            "UPDATE queue_items SET started_at = ? WHERE id = ?",
            (__import__("time").time() - 60, item))
    changed = q.reap()
    # retries=0, so a reclaimed item is dead-lettered straight away
    assert any(c["id"] == item and c["state"] in ("failed", "dead") for c in changed)


def test_auto_pause_after_consecutive_failures(tmp_path):
    q = Queue("flaky", backend="sqlite", db=str(tmp_path / "q.db"),
              retries=0, auto_pause_after=2)
    a = q.put({"n": 1})
    b = q.put({"n": 2})
    assert q.claim(worker_id="w").get("id") == a
    q.fail(a, "boom", worker_id="w")
    assert not q.paused()                       # 1 failure: not yet
    assert q.claim(worker_id="w").get("id") == b
    q.fail(b, "boom", worker_id="w")
    assert q.paused()                           # 2 consecutive: paused
    assert q.claim(worker_id="w") is None       # claims held
    q.resume()
    assert not q.paused()


def test_complete_resets_the_fail_streak(tmp_path):
    q = Queue("rec", backend="sqlite", db=str(tmp_path / "q.db"),
              retries=0, auto_pause_after=3)
    item = q.put({"n": 1})
    env = q.claim(worker_id="w")
    q.complete(env["id"], "ok", worker_id="w")
    assert q.metrics()["fail_streak"] == 0


def test_metrics_shape(tmp_path):
    q = Queue("met", backend="sqlite", db=str(tmp_path / "q.db"))
    q.put({"n": 1})
    m = q.metrics()
    assert m["counts"]["queued"] == 1
    assert m["inflight"] == 0
    assert m["wait"] is not None and m["wait"] >= 0
    assert m["paused"] is False and m["dead"] == 0
