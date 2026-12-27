"""The schedule runner: due math, firing, persisted state, CLI --once."""

from __future__ import annotations

import datetime as dt

from circuitflow.nodefns import schedule
from circuitflow.scheduler import (MemoryScheduleState, SqliteScheduleState,
                                   find_scheduled, is_due, run_due)

NOW = dt.datetime(2026, 12, 14, 10, 30, 0)


def test_done_jobs():
    calls = []

    @schedule(every=300)
    def poll():
        calls.append("poll")
        return "polled"

    @schedule(cron="0 9 * * *")
    def digest():
        calls.append("digest")
        return "digested"

    state = MemoryScheduleState()
    # every: first poll fires; cron 09:00 with catch_up fires once.
    fired = run_due([poll, digest], now=NOW, state=state, catch_up=True)
    assert [f["name"] for f in fired] == ["poll", "digest"]
    assert calls == ["poll", "digest"]

    # Immediately again: neither is due.
    assert run_due([poll, digest], now=NOW, state=state, catch_up=True) == []

    # Five minutes later: only `every`.
    later = NOW + dt.timedelta(minutes=5)
    fired = run_due([poll, digest], now=later, state=state, catch_up=True)
    assert [f["name"] for f in fired] == ["poll"]


def test_cron_without_catch_up_needs_a_near_fire():
    @schedule(cron="0 9 * * *")
    def digest():
        return "x"

    assert is_due({"cron": "0 9 * * *"}, now=NOW, last=None) is False
    assert is_due({"cron": "0 9 * * *"}, now=NOW, last=None, catch_up=True) is True
    just_after_nine = dt.datetime(2026, 12, 14, 9, 0, 30)
    assert is_due({"cron": "0 9 * * *"}, now=just_after_nine, last=None) is True


def test_failing_job_is_reported_and_stamped():
    @schedule(every=60)
    def broken():
        raise RuntimeError("boom")

    state = MemoryScheduleState()
    fired = run_due([broken], now=NOW, state=state)
    assert fired[0]["error"] == "RuntimeError: boom"
    assert state.get("broken") == NOW
    assert run_due([broken], now=NOW, state=state) == []


def test_input_argument_is_supplied():
    seen = []

    @schedule(every=60)
    def with_input(payload):
        seen.append(payload)
        return payload

    run_due([with_input], now=NOW, state=MemoryScheduleState())
    assert seen == [{}]


def test_sqlite_state_survives_reopen(tmp_path):
    path = str(tmp_path / "schedule.db")
    first = SqliteScheduleState(path)
    first.mark("poll", NOW)
    first.close()
    second = SqliteScheduleState(path)
    assert second.get("poll") == NOW
    assert second.get("missing") is None
    second.close()


def test_find_scheduled_on_module(tmp_path):
    module_file = tmp_path / "jobs.py"
    module_file.write_text(
        "from circuitflow import schedule\n\n\n"
        "@schedule(every=60)\ndef poll():\n    return 1\n\n\n"
        "def plain():\n    return 2\n",
        encoding="utf-8",
    )
    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location("jobs_mod", module_file)
    module = importlib.util.module_from_spec(spec)
    sys.modules["jobs_mod"] = module
    spec.loader.exec_module(module)
    found = find_scheduled(module)
    assert [f["name"] for f in found] == ["poll"]


def test_cli_schedule_once(tmp_path, monkeypatch, capsys):
    from circuitflow.__main__ import main

    flow_file = tmp_path / "jobs.py"
    flow_file.write_text(
        "from circuitflow import schedule\n\n\n"
        "@schedule(every=60)\ndef poll():\n    return 'polled'\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    db = str(tmp_path / "schedule.db")
    assert main(["schedule", str(flow_file), "--once", "--schedule-db", db,
                 "--no-record"]) == 0
    out = capsys.readouterr().out
    assert '"scheduled": "poll"' in out
    # Second --once right away: state says fired, nothing due.
    assert main(["schedule", str(flow_file), "--once", "--schedule-db", db,
                 "--no-record"]) == 0
    assert '"scheduled": "poll"' not in capsys.readouterr().out


# --- F3: tz, alert, claim -----------------------------------------------------

def test_schedule_tz_validation():
    import pytest
    from circuitflow.nodefns import schedule
    with pytest.raises(ValueError):
        schedule(cron="0 9 * * *", tz="Not/AZone")
    fn = schedule(cron="0 9 * * *", tz="America/New_York")(lambda: None)
    assert fn.__circuitflow_schedule__["tz"] == "America/New_York"


def test_job_moment_uses_the_zone():
    import datetime as dt
    from circuitflow.scheduler import _job_moment
    moment = _job_moment({"cron": "0 9 * * *", "tz": "America/New_York"},
                         dt.datetime(2026, 1, 1, 12, 0))
    assert moment.tzinfo is not None
    assert str(moment.tzinfo) == "America/New_York"


def test_alert_fires_on_error_and_on_late():
    import datetime as dt
    from circuitflow.scheduler import MemoryScheduleState, run_due

    alerts = []

    def bad():
        raise RuntimeError("nope")

    bad.__name__ = "bad"
    bad.__circuitflow_schedule__ = {"every": 60.0, "alert": alerts.append}
    late_job = lambda: "ok"
    late_job.__name__ = "late_job"
    late_job.__circuitflow_schedule__ = {"every": 60.0, "alert": alerts.append}

    state = MemoryScheduleState(initial={"late_job": dt.datetime.now() - dt.timedelta(minutes=10)})
    fired = run_due([bad, late_job], state=state)
    assert len(fired) == 2
    kinds = sorted(a.get("error") and "error" or "late" for a in alerts)
    assert kinds == ["error", "late"]


def test_sqlite_claim_takes_each_occurrence_once(tmp_path):
    import datetime as dt
    from circuitflow.scheduler import SqliteScheduleState, run_due

    db = str(tmp_path / "sched.db")
    state = SqliteScheduleState(db)
    moment = dt.datetime(2026, 1, 1, 9, 0, 0)
    assert state.claim("daily", moment, None) is True          # first firing
    assert state.claim("daily", moment, moment.timestamp() - 5) is False  # taken
    assert state.claim("daily", moment, moment.timestamp() + 60) is True  # next occurrence
