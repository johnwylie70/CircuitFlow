"""`circuitflow run|graph|new|runs|inspect|resume|schedule` — the standalone CLI (§20 outside modes).

    circuitflow run triage.py [--input JSON]     run the @flow, NDJSON events
    circuitflow graph triage.py                   inventory of marked callables
    circuitflow new myflow [--dir DIR]            scaffold a runnable flow
    circuitflow runs [--limit N]                  recorded runs, newest first
    circuitflow inspect RUN_ID                    one recorded run, with events
    circuitflow run FILE --park                   park at the first ui.* call
    circuitflow resume RUN_ID --answer JSON ...   replay answers, continue

`run` records the run by default (.circuitflow/runs.db, or
$CIRCUITFLOW_RUN_DB, or --record-db PATH; --no-record opts out) and
prints its runId on the closing line; `runs`/`inspect` read that store
back (DESIGN §75 P0, the first enterprise slice: durability of the
*record*, behind the runner seam — the flow file never changes).

`run` executes the file's REAL code under the trace runner and prints
one NDJSON event per node boundary to stdout, ending with a flow_done
or flow_error line; the exit code is 0/1 accordingly. `graph` reports
structure without executing flow bodies: the @flow/@agent/@station/
@tool/@proc-marked functions the module defines (reading a canvas
picture out of arbitrary code is the editor's parser, not the lib's).

Load errors, a missing @flow, and flow exceptions are reported as one
JSON line on stderr-shaped stdout ending `flow_error`, exit 1 — a
script can consume the stream without a traceback page.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import os
import sys
from typing import Any, List, Optional

from .core.runner import FlowCancelled, run as traced_run
from .parks import Parked


def _load(path: str):
    name = "circuitflow_cli_target"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError("cannot load %s" % path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _flow_entry(module: Any) -> Optional[str]:
    """The @flow-marked function (first defined), else `main`.

    Definition order is module __dict__ insertion order — dir() is
    alphabetical and would pick e.g. `failing` over `triage`.
    """
    for name, fn in vars(module).items():
        if name.startswith("_"):
            continue
        if callable(fn) and getattr(fn, "__circuitflow_flow__", None):
            return name
    return "main" if callable(getattr(module, "main", None)) else None


def _inventory(module: Any) -> dict:
    kinds = (
        ("__circuitflow_flow__", "flow"),
        ("__circuitflow_agent__", "agent"),
        ("__circuitflow_station__", "station"),
        ("__circuitflow_tool__", "tool"),
        ("__circuitflow_manager__", "manager"),
        ("__circuitflow_proc__", "proc"),
        ("__circuitflow_schedule__", "schedule"),
        ("__circuitflow_store__", "store"),
        ("__circuitflow_worker__", "worker"),
    )
    from .factory import Factory

    nodes: List[dict] = []
    factories = []
    for name in dir(module):
        if name.startswith("_"):
            continue
        fn = getattr(module, name)
        if isinstance(fn, Factory):
            nodes.append({"name": name, "kind": "factory"})
            factories.append(name)
            continue
        for attr, kind in kinds:
            if hasattr(fn, attr):
                nodes.append({"name": name, "kind": kind})
                break
    nodes.sort(key=lambda n: (n["kind"], n["name"]))
    return {"flow": _flow_entry(module), "nodes": nodes, "factories": factories}


def _record_db_path(args) -> Optional[str]:
    import os

    if getattr(args, "no_record", False):
        return None
    return (getattr(args, "record_db", None) or os.environ.get("CIRCUITFLOW_RUN_DB")
            or ".circuitflow/runs.db")


def _open_store(db_path: str):
    from .runstore import SqliteRunStore

    return SqliteRunStore(db_path)


def _cmd_run(args) -> int:
    if getattr(args, "otel", False):
        try:
            from .telemetry import configure_telemetry, is_configured

            if not is_configured():
                configure_telemetry(service_name="circuitflow-cli")
        except Exception as exc:
            print(json.dumps({"status": "flow_error",
                              "error": "telemetry: %s: %s" % (type(exc).__name__, exc)}))
            return 1
    try:
        module = _load(args.file)
    except Exception as exc:
        print(json.dumps({"status": "flow_error",
                          "error": "load: %s: %s" % (type(exc).__name__, exc)}))
        return 1
    entry = args.entry or _flow_entry(module)
    if entry is None or not callable(getattr(module, entry, None)):
        print(json.dumps({"status": "flow_error",
                          "error": "no @flow function (or main) in %s" % args.file}))
        return 1
    flow_input = json.loads(args.input) if args.input else {}
    if args.input_file:
        with open(args.input_file, encoding="utf-8") as fh:
            flow_input = json.load(fh)

    def on_event(event: dict) -> None:
        print(json.dumps(event, default=str), flush=True)

    db_path = _record_db_path(args)
    store = _open_store(db_path) if db_path else None
    run_id = store.start_run("%s:%s" % (args.file, entry), (flow_input,)) if store else None
    run_tag = {"runId": run_id} if run_id else {}
    try:
        result = traced_run(module, entry, (flow_input,), on_event=on_event,
                            run_store=store, run_id=run_id,
                            park_at_ui=bool(getattr(args, "park", False)))
    except Parked as park:
        print(json.dumps({"status": "flow_parked", "question": park.question,
                          "answer_with": "circuitflow resume %s --answer <JSON>" % run_id,
                          **run_tag}))
        return 0
    except FlowCancelled:
        print(json.dumps({"status": "flow_error", "error": "cancelled", **run_tag}))
        return 1
    except Exception as exc:
        print(json.dumps({"status": "flow_error",
                          "error": "%s: %s" % (type(exc).__name__, exc), **run_tag}))
        return 1
    finally:
        if store is not None:
            store.close()
    short = repr(result)
    if len(short) > 300:
        short = short[:300] + "…"
    print(json.dumps({"status": "flow_done", "result": short, **run_tag}))
    return 0


def _cmd_runs(args) -> int:
    store = _open_store(_record_db_path(args) or ".circuitflow/runs.db")
    try:
        print(json.dumps(store.list_runs(limit=args.limit), indent=2, default=str))
    finally:
        store.close()
    return 0


def _cmd_inspect(args) -> int:
    store = _open_store(_record_db_path(args) or ".circuitflow/runs.db")
    try:
        record = store.get_run(args.run_id)
    finally:
        store.close()
    if record is None:
        print(json.dumps({"error": "no run %s" % args.run_id}))
        return 1
    print(json.dumps(record, indent=2, default=str))
    return 0


def _parse_answer(text: str):
    try:
        return json.loads(text)
    except ValueError:
        return text


def _cmd_resume(args) -> int:
    """Replay stored answers plus the new one(s); park at the next question
    or run to completion. The flow file and entry come from the record
    (recorded as ``file:entry`` by `run`); --file overrides the file."""
    db_path = _record_db_path(args) or ".circuitflow/runs.db"
    store = _open_store(db_path)
    try:
        record = store.get_run(args.run_id)
        if record is None:
            print(json.dumps({"error": "no run %s" % args.run_id}))
            return 1
        if record.get("status") != "parked":
            print(json.dumps({"error": "run %s is %s, not parked" % (args.run_id, record.get("status"))}))
            return 1
        entry_record = str(record.get("entry") or "")
        recorded_file, _, recorded_entry = entry_record.rpartition(":")
        file_path = args.file or recorded_file
        entry = args.entry or recorded_entry
        if not file_path or not entry:
            print(json.dumps({"error": "run %s has no file:entry recorded; pass --file/--entry" % args.run_id}))
            return 1
        try:
            module = _load(file_path)
        except Exception as exc:
            print(json.dumps({"status": "flow_error",
                              "error": "load: %s: %s" % (type(exc).__name__, exc)}))
            return 1
        stored = ((record.get("park") or {}).get("answers") or [])
        answers = list(stored) + [_parse_answer(a) for a in (args.answer or [])]
        flow_args = record.get("args") or [{}]
        def on_event(event: dict) -> None:
            print(json.dumps(event, default=str), flush=True)
        try:
            result = traced_run(module, entry, tuple(flow_args), on_event=on_event,
                                run_store=store, run_id=args.run_id,
                                park_answers=answers)
        except Parked as park:
            print(json.dumps({"status": "flow_parked", "question": park.question,
                              "answer_with": "circuitflow resume %s --answer <JSON>" % args.run_id,
                              "runId": args.run_id}))
            return 0
        except Exception as exc:
            print(json.dumps({"status": "flow_error",
                              "error": "%s: %s" % (type(exc).__name__, exc),
                              "runId": args.run_id}))
            return 1
    finally:
        store.close()
    short = repr(result)
    if len(short) > 300:
        short = short[:300] + "…"
    print(json.dumps({"status": "flow_done", "result": short, "runId": args.run_id}))
    return 0


def _cmd_schedule(args) -> int:
    """Poll @schedule functions until interrupted (--once: one poll)."""
    import time as _time

    from .runstore import SqliteRunStore
    from .scheduler import SqliteScheduleState, run_due

    try:
        module = _load(args.file)
    except Exception as exc:
        print(json.dumps({"error": "load: %s: %s" % (type(exc).__name__, exc)}))
        return 1
    state = SqliteScheduleState(args.schedule_db or ".circuitflow/schedule.db")
    db_path = _record_db_path(args)
    store = SqliteRunStore(db_path) if db_path else None

    def on_event(event: dict) -> None:
        print(json.dumps(event, default=str), flush=True)

    try:
        while True:
            fired = run_due(module, state=state, catch_up=bool(args.catch_up),
                            run_store=store, on_event=on_event)
            for entry in fired:
                print(json.dumps({"scheduled": entry.get("name"),
                                  "result": entry.get("result"),
                                  "error": entry.get("error")}, default=str), flush=True)
            if args.once:
                return 0
            _time.sleep(max(0.05, float(args.interval)))
    except KeyboardInterrupt:
        return 0
    finally:
        state.close()
        if store is not None:
            store.close()


def _cmd_enqueue(args) -> int:
    from .jobs import SqliteJobQueue

    try:
        module = _load(args.file)
    except Exception as exc:
        print(json.dumps({"error": "load: %s: %s" % (type(exc).__name__, exc)}))
        return 1
    entry = args.entry or _flow_entry(module)
    if entry is None:
        print(json.dumps({"error": "no @flow function (or main) in %s" % args.file}))
        return 1
    flow_input = json.loads(args.input) if args.input else {}
    if args.input_file:
        with open(args.input_file, encoding="utf-8") as fh:
            flow_input = json.load(fh)
    queue = SqliteJobQueue(args.queue_db or ".circuitflow/jobs.db")
    try:
        job_id = queue.enqueue(args.file, entry, flow_input)
    finally:
        queue.close()
    print(json.dumps({"jobId": job_id, "file": args.file, "entry": entry}))
    return 0


def _cmd_worker(args) -> int:
    import time as _time

    from .jobs import SqliteJobQueue, process_one

    queue = SqliteJobQueue(args.queue_db or ".circuitflow/jobs.db")
    db_path = _record_db_path(args)
    store = _open_store(db_path) if db_path else None

    def on_event(event: dict) -> None:
        print(json.dumps(event, default=str), flush=True)

    try:
        while True:
            done = process_one(queue, _load, run_store=store, on_event=on_event)
            if done is None:
                if args.once:
                    return 0
                _time.sleep(max(0.05, float(args.interval)))
                continue
            print(json.dumps({"job": done["jobId"], "entry": done["entry"],
                              "status": done["status"], "error": done["error"]},
                             default=str), flush=True)
            if args.once:
                return 0
    except KeyboardInterrupt:
        return 0
    finally:
        queue.close()
        if store is not None:
            store.close()


_BUNDLE_TEMPLATES = {
    "fastapi": (
        "from circuitflow.serve import build_app, serve\n"
        "from {stem} import {entry} as flow_fn\n\n"
        "app = build_app({{\"/webhook\": flow_fn}})\n\n"
        "if __name__ == \"__main__\":\n"
        "    serve({{\"/webhook\": flow_fn}})\n",
        "circuitflow[serve]\n",
        "FastAPI app (`app.py`): run `python app.py` or serve `app:app` "
        "with uvicorn/gunicorn. POST JSON to /webhook.\n",
    ),
    "flask": (
        "from circuitflow.serve import flask_app\n"
        "from {stem} import {entry} as flow_fn\n\n"
        "app = flask_app({{\"/webhook\": flow_fn}})\n\n"
        "if __name__ == \"__main__\":\n"
        "    app.run(host=\"127.0.0.1\", port=5000)\n",
        "circuitflow[flask]\n",
        "Flask WSGI app (`app.py`): `gunicorn 'app:app'` in production, "
        "`python app.py` locally. POST JSON to /webhook.\n",
    ),
    "starlette": (
        "from circuitflow.serve import starlette_app\n"
        "from {stem} import {entry} as flow_fn\n\n"
        "app = starlette_app({{\"/webhook\": flow_fn}})\n",
        "circuitflow[starlette]\n",
        "Starlette ASGI app (`app.py`): serve `app:app` with uvicorn. "
        "POST JSON to /webhook.\n",
    ),
    "django": (
        "from circuitflow.serve import django_urls\n"
        "from {stem} import {entry} as flow_fn\n\n"
        "# include in your project's urls.py:\n"
        "#   urlpatterns += django_urls({{\"/webhook\": flow_fn}})\n"
        "urlpatterns = django_urls({{\"/webhook\": flow_fn}})\n",
        "circuitflow[django]\n",
        "Django urlconf (`app.py` exports `urlpatterns`): include it from "
        "your project's urls.py. POST JSON to /webhook.\n",
    ),
    "lambda": (
        "from circuitflow.serve import lambda_handler\n"
        "from {stem} import {entry} as flow_fn\n\n"
        "handler = lambda_handler({{\"/webhook\": flow_fn}})\n",
        "circuitflow\n",
        "AWS Lambda handler (`handler.py`): zip this directory (or use "
        "aws-lambda-py) with `handler.handler` as the entry point. "
        "API Gateway proxy format, routed by path.\n",
    ),
    "stdlib": (
        "from circuitflow.serve import serve_stdlib\n"
        "from {stem} import {entry} as flow_fn\n\n"
        "if __name__ == \"__main__\":\n"
        "    serve_stdlib({{\"/webhook\": flow_fn}})\n",
        "circuitflow\n",
        "Zero-dependency server (`app.py`): `python app.py`. POST JSON "
        "to /webhook. Local testing and tiny hosts.\n",
    ),
}


def _cmd_queue(args) -> int:
    from .queues import run_workers

    if getattr(args, "queue_db", None):
        os.environ["CIRCUITFLOW_QUEUE_DB"] = args.queue_db
    module = _load(args.file)
    db_path = _record_db_path(args)
    store = _open_store(db_path) if db_path else None

    def on_event(event: dict) -> None:
        print(json.dumps(event, default=str), flush=True)

    try:
        summary = run_workers(module, once=bool(args.once),
                              interval=float(args.interval),
                              run_store=store, on_event=on_event,
                              only=getattr(args, "queue", None) or None,
                              lanes=getattr(args, "lanes", None))
        print(json.dumps(summary, default=str), flush=True)
    finally:
        if store is not None:
            store.close()
    return 0


def _cmd_bundle(args) -> int:
    """Write a runnable deploy directory for one flow file.

    The bundle is a copy of your flow file plus a generated entrypoint
    for the target dialect, requirements, and a README — plain files
    you own and can edit, not a packaged artifact format.
    """
    import re as _re
    from pathlib import Path as _Path

    try:
        module = _load(args.file)
    except Exception as exc:
        print(json.dumps({"error": "load: %s: %s" % (type(exc).__name__, exc)}))
        return 1
    entry = args.entry or _flow_entry(module)
    if entry is None:
        print(json.dumps({"error": "no @flow function (or main) in %s" % args.file}))
        return 1
    source = _Path(args.file)
    stem = _re.sub(r"[^0-9A-Za-z_]", "_", source.stem) or "flow"
    if stem[0].isdigit():
        stem = "flow_" + stem
    out = _Path(args.out or "./bundle")
    if out.exists() and any(out.iterdir()) and not args.force:
        print(json.dumps({"error": "%s already exists and is not empty (pass --force)" % out}))
        return 1
    out.mkdir(parents=True, exist_ok=True)
    entrypoint_name = "handler.py" if args.target == "lambda" else "app.py"
    template, requirements, readme_line = _BUNDLE_TEMPLATES[args.target]
    (out / (stem + ".py")).write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    (out / entrypoint_name).write_text(
        template.format(stem=stem, entry=entry), encoding="utf-8")
    (out / "requirements.txt").write_text(requirements, encoding="utf-8")
    (out / "README.md").write_text(
        "# %s — bundled %s deployable\n\n"
        "Flow: `%s.py` (entry `%s`). Entrypoint: `%s`.\n\n%s\n"
        "Set credentials in the environment (never in code); see "
        "`circuitflow` docs, Models → Credentials.\n"
        % (source.stem, args.target, stem, entry, entrypoint_name, readme_line),
        encoding="utf-8")
    print(json.dumps({"bundle": str(out), "target": args.target,
                      "entrypoint": entrypoint_name, "flow": stem + ".py",
                      "entry": entry}))
    return 0


def _cmd_eval(args) -> int:
    """Evaluate one callable in a Python file over a dataset; CI-friendly exit 0/1."""
    from . import evalkit

    if getattr(args, "otel", False):
        try:
            from .telemetry import configure_telemetry, is_configured

            if not is_configured():
                configure_telemetry(service_name="circuitflow-cli")
        except Exception as exc:
            print(json.dumps({"status": "eval_error",
                              "error": "telemetry: %s: %s" % (type(exc).__name__, exc)}))
            return 1

    def fail(message: str) -> int:
        print(json.dumps({"status": "eval_error", "error": message}))
        return 1

    try:
        module = _load(args.file)
    except Exception as exc:
        return fail("load: %s: %s" % (type(exc).__name__, exc))
    entry = args.entry or _flow_entry(module)
    if not entry or not callable(getattr(module, entry, None)):
        return fail("no callable entry — pass --entry NAME (or define a @flow / main)")
    fn = getattr(module, entry)
    if getattr(args, "inputs", None):
        try:
            inputs = evalkit.load_inputs(args.inputs)
        except Exception as exc:
            return fail("inputs: %s: %s" % (type(exc).__name__, exc))
        try:
            generated = evalkit.generate(
                fn, inputs,
                retries=int(args.retries or 0), timeout=args.timeout,
                metadata={"name": "%s:%s" % (args.file, entry), "inputs": str(args.inputs)},
            )
        except Exception as exc:
            return fail("generate: %s: %s" % (type(exc).__name__, exc))
        output_path = None
        if args.output:
            try:
                output_path = generated.save(args.output)
            except Exception as exc:
                return fail("output: %s: %s" % (type(exc).__name__, exc))
        payload = {
            "status": "generate_done", "ok": generated.ok,
            "total": generated.total, "succeeded": generated.succeeded,
            "errors": generated.errors, "duration_ms": generated.duration_ms,
            "summary": generated.summary(),
        }
        if output_path:
            payload["output"] = output_path
        else:
            payload["results"] = [r.to_dict() for r in generated.results]
        print(json.dumps(payload, default=str))
        return 0 if generated.ok else 1

    if getattr(args, "review", None):
        try:
            cases = evalkit.load_review(args.review)
        except Exception as exc:
            return fail("review: %s: %s" % (type(exc).__name__, exc))
        dataset_source = args.review
    elif getattr(args, "dataset", None):
        try:
            cases = evalkit.load_cases(args.dataset)
        except Exception as exc:
            return fail("dataset: %s: %s" % (type(exc).__name__, exc))
        dataset_source = args.dataset
    else:
        return fail("give --dataset (labeled cases), --review (reviewed sheet) or --inputs (generate outputs)")

    judge_kind = str(args.judge or "exact").lower()
    threshold = args.threshold
    judge = None
    if judge_kind == "exact":
        threshold = 1.0 if threshold is None else float(threshold)
    elif judge_kind == "normalized":
        threshold = 1.0 if threshold is None else float(threshold)
        judge = evalkit.normalized_judge()
    elif judge_kind == "similarity":
        threshold = 0.8 if threshold is None else float(threshold)
        judge = evalkit.similarity_judge(threshold)
    elif judge_kind in ("token-f1", "token_f1"):
        threshold = 0.8 if threshold is None else float(threshold)
        judge = evalkit.token_f1_judge(threshold)
    elif judge_kind == "llm":
        if not args.rubric:
            return fail("--judge llm needs --rubric TEXT or a rubric file path")
        if not args.judge_model:
            return fail("--judge llm needs --judge-model NAME (a CONFIG binding or model id)")
        threshold = 0.7 if threshold is None else float(threshold)
        rubric_text = args.rubric
        try:
            from pathlib import Path

            candidate = Path(rubric_text).expanduser()
            if candidate.is_file():
                rubric_text = candidate.read_text(encoding="utf-8")
        except Exception:
            pass
        try:
            judge = evalkit.llm_judge(
                args.judge_model, rubric_text, threshold=threshold,
                config=getattr(module, "CONFIG") if isinstance(getattr(module, "CONFIG"), dict) else None,
            )
        except Exception as exc:
            return fail("judge setup: %s: %s" % (type(exc).__name__, exc))
    else:
        return fail("unknown --judge %r (exact, normalized, similarity, token-f1, llm)" % judge_kind)

    meta = {"name": "%s:%s" % (args.file, entry), "dataset": str(dataset_source), "judge": judge_kind}
    repeats = int(getattr(args, "repeats", 1) or 1)
    if repeats > 1:
        try:
            report = evalkit.evaluate_repeated(
                fn, cases, repeats=repeats, judge=judge, threshold=threshold,
                retries=int(args.retries or 0), timeout=args.timeout,
            )
        except Exception as exc:
            return fail("eval: %s: %s" % (type(exc).__name__, exc))
        ok = report.ok
        if args.fail_under is not None and report.all_pass_rate < float(args.fail_under):
            ok = False
        payload = {
            "status": "eval_done", "ok": ok, "repeats": report.repeats,
            "total": report.total, "all_pass_rate": report.all_pass_rate,
            "mean_pass_rate": report.mean_pass_rate, "flake_rate": report.flake_rate,
            "pass_at_1": report.pass_at_k(1), "summary": report.summary(),
            "reliability": report.to_dict(),
        }
        if args.output:
            from pathlib import Path
            out = Path(args.output)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(report.to_dict(), indent=2, default=str), encoding="utf-8")
            payload["output"] = str(out)
        print(json.dumps(payload, default=str))
        return 0 if ok else 1

    try:
        config = getattr(module, "CONFIG", None)
        if not isinstance(config, dict):
            config = {}
        concurrency = int(args.concurrency
                           or (config.get("eval") or {}).get("concurrency")
                           or 1)
        if concurrency > 1:
            report = asyncio.run(evalkit.evaluate_async(
                fn, cases, judge=judge, threshold=threshold,
                retries=int(args.retries or 0), timeout=args.timeout,
                concurrency=concurrency, metadata=meta,
            ))
        else:
            report = evalkit.evaluate(
                fn, cases, judge=judge, threshold=threshold,
                retries=int(args.retries or 0), timeout=args.timeout,
                metadata=meta,
            )
    except Exception as exc:
        return fail("eval: %s: %s" % (type(exc).__name__, exc))
    ok = report.ok
    if args.fail_under is not None and report.pass_rate < float(args.fail_under):
        ok = False
    diff = None
    if args.baseline:
        try:
            baseline = evalkit.Report.load(args.baseline)
        except Exception as exc:
            return fail("baseline: %s: %s" % (type(exc).__name__, exc))
        diff = report.compare(baseline)
        if args.fail_on_regression and not diff.ok:
            ok = False
    output_path = None
    if args.output:
        try:
            output_path = report.save(args.output)
        except Exception as exc:
            return fail("output: %s: %s" % (type(exc).__name__, exc))
    payload = {
        "status": "eval_done", "ok": ok,
        "passed": report.passed, "total": report.total,
        "pass_rate": report.pass_rate, "mean_score": report.mean_score,
        "duration_ms": report.duration_ms,
        "failures": [r.name for r in report.failures()],
        "summary": report.summary(),
    }
    if report.metadata.get("eval_id"):
        payload["eval_id"] = report.metadata["eval_id"]
    if report.metadata.get("model"):
        payload["model"] = report.metadata["model"]
    if report.total_cost is not None:
        payload["total_cost"] = report.total_cost
    if report.usage:
        payload["usage"] = report.usage
    auto_delta = report.metadata.get("baseline_delta")
    auto_diff = getattr(report, "baseline_diff", None)
    if report.metadata.get("baseline_id") and auto_delta is not None:
        payload["auto_baseline"] = {
            "id": report.metadata["baseline_id"],
            "delta": auto_delta,
        }
        if isinstance(auto_diff, dict):
            payload["auto_baseline"]["diff"] = auto_diff
    if output_path:
        payload["output"] = output_path
    if diff is not None:
        payload["diff"] = diff.to_dict()
        payload["diff_summary"] = diff.summary()
    print(json.dumps(payload, default=str))
    if report.metadata.get("eval_id"):
        bits = ["%d/%d passed (%.1f%%)" % (
            report.passed, report.total, (report.pass_rate or 0.0) * 100.0)]
        if auto_delta is not None:
            bits.append("%+.1f pts vs %s" % (auto_delta * 100.0, report.metadata.get("baseline_id")))
        if isinstance(auto_diff, dict):
            regressed = auto_diff.get("regressed") or []
            fixed = auto_diff.get("fixed") or []
            if regressed:
                bits.append("%d regressed" % len(regressed))
            elif fixed:
                bits.append("%d fixed" % len(fixed))
        if report.total_cost is not None:
            bits.append("$%.4f" % report.total_cost)
        bits.append(str(report.metadata["eval_id"]))
        try:
            from .state import state_db_path

            bits.append(state_db_path())
        except Exception:
            pass
        print("✓ " + " · ".join(bits), file=sys.stderr)
    return 0 if ok else 1


def _state_store(args):
    from .state import SqliteStateStore, state_db_path

    path = getattr(args, "state_db", None) or state_db_path()
    return SqliteStateStore(path), path


def _state_fail(args, message: str, exc: Optional[Exception] = None) -> int:
    if getattr(args, "json", False):
        print(json.dumps({"status": "error", "error": message}, default=str))
    else:
        print("error: %s" % message, file=sys.stderr)
    return 1


def _cmd_models(args) -> int:
    """`circuitflow models list|show|promote|rollback|history` — the version ledger."""
    try:
        store, path = _state_store(args)
    except Exception as exc:
        return _state_fail(args, "state ledger unavailable: %s" % exc)
    try:
        sub = args.models_command
        if sub == "list":
            items = store.list_models()
            if getattr(args, "json", False):
                print(json.dumps(items, indent=2, default=str))
                return 0
            if not items:
                print("no model versions recorded yet (package a tuned model, or pass --state-db)")
                return 0
            for item in items:
                aliases = ", ".join("%s→@%s" % (k, v) for k, v in (item.get("aliases") or {}).items())
                extra = (" · " + aliases) if aliases else ""
                print("%s  @%s  (%d version%s)  %s%s" % (
                    item["name"], item["latest"], item["versions"],
                    "" if item["versions"] == 1 else "s", item["hash"], extra,
                ))
            return 0
        if sub == "show":
            from .state import parse_model_ref

            name, selector = parse_model_ref(args.name)
            version = getattr(args, "version", None)
            if version is None and selector and str(selector).isdigit():
                version = int(selector)
            alias = selector if (selector and not str(selector).isdigit()) else None
            if version is None and alias is None:
                rec = store.get_model(name)
            else:
                rec = store.get_model(name, version=version, alias=alias)
            if rec is None:
                return _state_fail(args, "no model version %s" % args.name)
            record = dict(rec)
            record["versions"] = [v["version"] for v in store.list_versions(name)]
            record["history"] = store.history(name)
            if getattr(args, "json", False):
                print(json.dumps(record, indent=2, default=str))
                return 0
            print("%s@%s · hash %s · created %s" % (rec["name"], rec["version"], rec["hash"], rec["created_at"]))
            if rec.get("aliases"):
                print("  aliases: " + ", ".join("%s→@%s" % (k, v) for k, v in rec["aliases"].items()))
            score = rec.get("scorecard") or {}
            if isinstance(score, dict) and score:
                tuned = score.get("tuned") or {}
                base = score.get("base") or {}
                if isinstance(tuned, dict):
                    print("  held-out: %s (n=%s) vs base %s · %s" % (
                        tuned.get("pass_rate"), tuned.get("n"), base.get("pass_rate") if isinstance(base, dict) else "—",
                        "PROMOTED" if score.get("promoted") else "held",
                    ))
            print("  versions: %s" % ", ".join("@%s" % v["version"] for v in store.list_versions(name)))
            if rec.get("bundle_path"):
                print("  bundle: %s" % rec["bundle_path"])
            if rec.get("manifest_path"):
                print("  manifest: %s" % rec["manifest_path"])
            if rec.get("entry"):
                print("  binding: %s" % json.dumps(rec["entry"], sort_keys=True))
            if rec.get("lineage"):
                print("  lineage: %s" % json.dumps(rec["lineage"], sort_keys=True))
            return 0
        if sub == "promote":
            from .state import parse_model_ref

            name, selector = parse_model_ref(args.name)
            version = getattr(args, "version", None)
            if version is None and selector and str(selector).isdigit():
                version = int(selector)
            try:
                rec = store.promote(name, version, alias=args.to, by=args.by, note=args.note)
            except Exception as exc:
                return _state_fail(args, str(exc))
            try:
                from .state import _fire

                _fire("model.promoted", rec)
            except Exception:
                pass
            if getattr(args, "json", False):
                print(json.dumps(rec, indent=2, default=str))
            else:
                prev = rec.get("previous_version")
                extra = (" · previous @%s kept for rollback" % prev) if prev is not None else ""
                print("✓ promoted %s@%s → %s%s · %s" % (name, rec["version"], args.to, extra, path))
            return 0
        if sub == "rollback":
            try:
                rec = store.rollback(args.name, alias=args.to, by=args.by, note=args.note)
            except Exception as exc:
                return _state_fail(args, str(exc))
            try:
                from .state import _fire

                _fire("model.rolled_back", rec)
            except Exception:
                pass
            if getattr(args, "json", False):
                print(json.dumps(rec, indent=2, default=str))
            else:
                print("✓ rolled back %s → @%s · %s" % (args.to, rec["version"], path))
            return 0
        if sub == "history":
            items = store.history(args.name, alias=getattr(args, "alias", None))
            if getattr(args, "json", False):
                print(json.dumps(items, indent=2, default=str))
                return 0
            if not items:
                print("no promotion history for %s" % args.name)
                return 0
            for item in items:
                prev = (" (was @%s)" % item["previous_version"]) if item.get("previous_version") is not None else ""
                print("%s  %-8s %s@%s → %s%s  %s%s" % (
                    item["created_at"], item["action"], item["name"], item["version"],
                    item["alias"], prev, item.get("by") or "—",
                    (" · " + item["note"]) if item.get("note") else "",
                ))
            return 0
        return _state_fail(args, "unknown models command")
    finally:
        store.close()


def _cmd_pricing(args) -> int:
    """`circuitflow pricing list|show|set` — the local model price table."""
    try:
        store, path = _state_store(args)
    except Exception as exc:
        return _state_fail(args, "state ledger unavailable: %s" % exc)
    try:
        sub = args.pricing_command
        if sub == "list":
            rows = store.list_prices()
            if getattr(args, "json", False):
                print(json.dumps(rows, indent=2, default=str))
                return 0
            for row in rows:
                print("%-28s in %-8s out %-8s cache-read %-7s · %s per %s %s · %s" % (
                    row["model"], row["input"], row["output"], row["cache_read"],
                    row["currency"], format(row["unit"], ","), row["effective_date"] or "—",
                    row["source"],
                ))
            return 0
        if sub == "show":
            row = store.get_price(args.model)
            if row is None:
                return _state_fail(
                    args,
                    "no price for %r — set it with `circuitflow pricing set %s --input ... --output ...`"
                    % (args.model, args.model),
                )
            if getattr(args, "json", False):
                print(json.dumps(row, indent=2, default=str))
            else:
                print("model: %s" % row["model"])
                for key in ("input", "output", "cache_read", "cache_write"):
                    print("  %-12s %s" % (key, row[key]))
                print("  currency     %s per %s tokens" % (row["currency"], format(row["unit"], ",")))
                print("  source       %s%s" % (row["source"], (" · " + row["effective_date"]) if row["effective_date"] else ""))
            return 0
        if sub == "set":
            row = store.set_price(
                args.model, args.input, args.output,
                cache_read=args.cache_read, cache_write=args.cache_write,
                currency=args.currency, unit=args.unit, source=args.source,
                effective_date=args.effective_date or "",
            )
            if getattr(args, "json", False):
                print(json.dumps(row, indent=2, default=str))
            else:
                print("✓ set %s · input %s / output %s %s per %s · %s" % (
                    row["model"], row["input"], row["output"], row["currency"],
                    format(row["unit"], ","), path,
                ))
            return 0
        return _state_fail(args, "unknown pricing command")
    finally:
        store.close()


def _cmd_state(args) -> int:
    """`circuitflow state show|export` — inspect the local MLOps ledger."""
    try:
        store, path = _state_store(args)
    except Exception as exc:
        return _state_fail(args, "state ledger unavailable: %s" % exc)
    try:
        if args.state_command == "show":
            models = store.list_models()
            evals = store.list_evals(limit=1000)
            prices = store.list_prices()
            payload = {
                "db": path,
                "models": len(models),
                "model_versions": sum(item["versions"] for item in models),
                "evals": len(evals),
                "prices": len(prices),
                "aliases": {item["name"]: item.get("aliases") or {} for item in models if item.get("aliases")},
            }
            if getattr(args, "json", False):
                print(json.dumps(payload, indent=2, default=str))
            else:
                print("ledger: %s" % path)
                print("  model versions : %d across %d model%s" % (
                    payload["model_versions"], payload["models"], "" if payload["models"] == 1 else "s"))
                print("  eval runs      : %d" % payload["evals"])
                print("  prices         : %d" % payload["prices"])
                if payload["aliases"]:
                    print("  aliases        : %s" % json.dumps(payload["aliases"], sort_keys=True))
            return 0
        if args.state_command == "export":
            payload = {
                "db": path,
                "models": store.list_models(),
                "versions": {m["name"]: store.list_versions(m["name"]) for m in store.list_models()},
                "evals": store.list_evals(limit=10000),
                "prices": store.list_prices(),
            }
            print(json.dumps(payload, indent=2, default=str))
            return 0
        return _state_fail(args, "unknown state command")
    finally:
        store.close()


def _cmd_graph(args) -> int:
    try:
        module = _load(args.file)
    except Exception as exc:
        print(json.dumps({"error": "load: %s: %s" % (type(exc).__name__, exc)}))
        return 1
    print(json.dumps(_inventory(module), indent=2))
    return 0


def _cmd_services(args) -> int:
    """`circuitflow services …` — the service catalog: list / search / probe / describe.

    Discovery + health for the `api(...)` resolver. `list`/`search` read the
    catalog index (local dir ∪ cache ∪ bundled — offline-aware, never the CDN);
    `probe`/`describe` resolve the service and check it.
    """
    from . import services as _services
    cmd = getattr(args, "services_command", None)
    if cmd in ("list", "search"):
        query = (getattr(args, "query", "") or "").lower().strip()
        names = sorted(_services.list_services())
        if query:
            names = [n for n in names if query in n.lower()]
        print(json.dumps(names, indent=2))
        return 0
    if cmd == "probe":
        result = _services.probe(args.name, token_env=getattr(args, "token_env", None),
                                 allow_private=getattr(args, "allow_private", False))
        print(json.dumps(result, indent=2))
        return 0 if result.get("ok") else 1
    if cmd == "describe":
        try:
            manifest = _services.resolve_manifest(args.name)
        except _services.ApiError as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        servers = manifest.get("servers") or []
        base = str((servers[0] or {}).get("url") or "") if servers else ""
        ops = []
        for path, item in (manifest.get("paths") or {}).items():
            if not isinstance(item, dict):
                continue
            for method, operation in item.items():
                if method.lower() not in ("get", "post", "put", "patch", "delete") or not isinstance(operation, dict):
                    continue
                ops.append({
                    "operationId": operation.get("operationId") or "%s %s" % (method, path),
                    "method": method.upper(),
                    "path": path,
                    "summary": operation.get("summary") or "",
                })
        print(json.dumps({"service": args.name, "baseUrl": base, "operations": ops}, indent=2))
        return 0
    print(json.dumps({"error": "unknown services command: %r" % cmd}))
    return 2


_SCAFFOLD_FLOW = '''"""A first CircuitFlow flow — plain Python, zero dependencies to run it.

    python flow.py            # runs the example below
    circuitflow run flow.py --input '{"ticket": "checkout is broken"}'

The graph lives in the code: calls are steps, `if` is a branch,
`return` is the end. Open the same file in Circuitry Studio and it
appears as a diagram beside this code.
"""

from circuitflow import agent, flow


@agent(model="fast")
def classify(ticket: str) -> str:
    """Classify this support ticket as billing, bug or question.
    Reply with the category word only."""


def page_oncall(ticket: str) -> dict:
    return {"paged": ticket}


def queue(ticket: str) -> dict:
    return {"queued": ticket}


@flow
def triage(input: dict) -> dict:
    ticket = input.get("ticket", "")
    # Standalone runs have no model credential handy in every shell, so
    # the example's step is a plain function; swap classify() in when
    # you have one configured in CONFIG["models"].
    severity = ticket.split(":")[0].strip().lower() or "question"
    if severity == "bug":
        return page_oncall(ticket)
    return queue(ticket)


if __name__ == "__main__":
    print(triage({"ticket": "bug: checkout is broken"}))
'''

_SCAFFOLD_README = """# {name}

A CircuitFlow flow. The code is the program; run it:

```bash
pip install circuitflow
python flow.py
circuitflow run flow.py --input '{{"ticket": "bug: checkout is broken"}}'
```

Edit `flow.py` freely — in Circuitry Studio the same file appears as a
live diagram beside the code, and canvas edits patch the code.
"""


def _cmd_new(args) -> int:
    import re
    from pathlib import Path

    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.name):
        print(json.dumps({"error": "invalid name %r (letters, digits, - and _ only)" % args.name}))
        return 1
    target = Path(args.dir) / args.name
    if target.exists() and any(target.iterdir()):
        print(json.dumps({"error": "%s already exists and is not empty" % target}))
        return 1
    target.mkdir(parents=True, exist_ok=True)
    (target / "flow.py").write_text(_SCAFFOLD_FLOW, encoding="utf-8")
    (target / "README.md").write_text(
        _SCAFFOLD_README.format(name=args.name), encoding="utf-8")
    print("created %s/flow.py" % target)
    print("created %s/README.md" % target)
    print("run it: python %s" % (target / "flow.py"))
    return 0


def _fleet_manager_from_file(path: str, registry: Optional[str], db: str):
    from .fleet_server import FleetManager
    if path:
        module = _load(path)
        for value in vars(module).values():
            if isinstance(value, FleetManager):
                return value
    servers = []
    if registry:
        from .fleet import parse_registry_file
        servers = parse_registry_file(registry)
    return FleetManager(store_path=db, servers=servers)


def _cmd_fleet(args) -> int:
    if args.fleet_command == "key":
        from .fleet_server import FleetManager
        manager = FleetManager(store_path=args.db)
        issued = manager.issue_key(args.factory_id)
        print(json.dumps(issued, indent=2))
        return 0
    if args.fleet_command == "status":
        rows = []
        if args.db and os.path.isfile(args.db):
            from .fleet_server import FleetStore
            store = FleetStore(args.db)
            try:
                for factory in store.list_factories():
                    snap = factory.get("snapshot") or {}
                    rows.append({"factory_ref": factory.get("factory_ref"),
                                 "base_url": factory.get("base_url"),
                                 "info": snap.get("info") or {},
                                 "snapshot_at": snap.get("at")})
            finally:
                store.close()
        else:
            from .fleet import FleetError, RemoteFactory, parse_registry_file
            for entry in parse_registry_file(args.registry):
                token = entry.get("token") or (
                    os.environ.get(str(entry.get("token_env"))) if entry.get("token_env") else None)
                try:
                    info = RemoteFactory(str(entry["url"]), token).info()
                    rows.append({"factory_ref": info.get("factory_ref"), "base_url": entry["url"], "info": info})
                except FleetError as exc:
                    rows.append({"factory_ref": None, "base_url": entry["url"], "error": str(exc)})
        if args.json:
            print(json.dumps(rows, indent=2))
        else:
            for row in rows:
                info = row.get("info") or {}
                counts = (info.get("lane_counts") or {}).get("by_state") or {}
                label = row.get("error") or ("%s %s" % (info.get("execution") or "", counts))
                print("%s\t%s\t%s" % (row.get("factory_ref") or "?", row.get("base_url") or "", label))
        return 1 if any(r.get("error") for r in rows) else 0
    manager = _fleet_manager_from_file(args.file, args.registry, args.db)
    manager.serve_ui(host=args.host, port=args.port, block=True)
    return 0


def _add_deploy_args(parser) -> None:
    """The shared deploy flags (docs/deploy.md)."""
    parser.add_argument("--provider", default="circuitry",
                        choices=["circuitry", "aws", "gcp", "azure", "kubernetes"],
                        help="where to deploy (default: circuitry)")
    parser.add_argument("--target", default="fastapi",
                        choices=["fastapi", "flask", "starlette", "django", "lambda", "stdlib"],
                        help="serve dialect for an API deploy (default: fastapi)")
    parser.add_argument("--entry", default=None, help="entry function (default: the @flow, else main)")
    parser.add_argument("--region", "--location", default=None, dest="region",
                        help="provider region/location, e.g. eu-west-1 / westeurope")
    parser.add_argument("--name", default=None, help="deployment/machine name")
    parser.add_argument("--namespace", default=None, help="kubernetes namespace")
    parser.add_argument("--machine", default=None, help="Circuitry cloud machine (circuitry provider)")
    parser.add_argument("--cpus", type=int, default=2, choices=[1, 2, 4],
                        help="cores when creating a machine (circuitry provider)")
    parser.add_argument("--sleep", type=int, default=30, dest="sleep_minutes",
                        help="idle minutes before sleep (circuitry provider)")
    parser.add_argument("--network", default="public", choices=["public", "private"],
                        help="public ingress (default) or private-only")
    parser.add_argument("--enterprise", action="store_true",
                        help="image to your registry + config files for review (external providers)")
    parser.add_argument("--offline", action="store_true",
                        help="bundle an offline image tarball instead of deploying")
    parser.add_argument("--project", default=None, help="GCP project id (default: gcloud config)")
    parser.add_argument("--subscription", default=None, help="Azure subscription id/name (default: az default)")
    parser.add_argument("--resource-group", default=None, help="Azure resource group (default: <name>-rg)")
    parser.add_argument("--environment", default=None, help="Azure Container Apps environment (default: <name>-env)")
    parser.add_argument("--image", default=None, help="container image with registry, e.g. 123.dkr.ecr.eu-west-2.amazonaws.com/myapp:latest")
    parser.add_argument("--min-instances", type=int, default=0, dest="min_instances",
                        help="minimum warm instances/replicas (0 = scale to zero; factories need 1 to stay up)")
    parser.add_argument("--job", action="store_true", help="run-once job instead of a standing service (factories)")
    parser.add_argument("--context", default=None, help="kubectl context (kubernetes provider)")
    parser.add_argument("--execution-role", default=None, help="AWS ECS Express execution role ARN")
    parser.add_argument("--task-role", default=None, help="AWS ECS Express task role ARN")
    parser.add_argument("--infrastructure-role", default=None, help="AWS ECS Express infrastructure role ARN")
    parser.add_argument("--out", default=None, help="bundle output directory (external providers)")
    parser.add_argument("--force", action="store_true", help="allow a non-empty output directory")
    parser.add_argument("--dry-run", action="store_true", dest="dry_run",
                        help="write files and print commands; change nothing")


def _cloud_call(fn, **kwargs):
    """Run a cloud.py operation; errors print as one JSON line, exit 1."""
    from . import cloud
    try:
        result = fn(**kwargs)
    except cloud.CliError as exc:
        print(json.dumps({"error": str(exc)}))
        return 1
    if isinstance(result, dict):
        print(json.dumps(result, indent=2))
    else:
        print(result)
    return 0


def _cmd_cloud(args) -> int:
    from . import cloud
    command = args.command
    if command == "login":
        return _cloud_call(cloud.login, no_browser=args.no_browser)
    if command == "logout":
        return _cloud_call(cloud.logout)
    if command == "token":
        try:
            print(cloud.print_token())
        except cloud.CliError as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        return 0
    if command == "whoami":
        return _cloud_call(cloud.whoami)
    if command == "open":
        return _cloud_call(cloud.open_machine, name=args.name)
    if command == "usage":
        return _cloud_call(cloud.usage, name=args.name, all_machines=args.all_machines)
    if command == "machine":
        sub = args.machine_command
        if sub == "create":
            return _cloud_call(cloud.machine_create, name=args.name, cpus=args.cpus,
                               sleep_minutes=args.sleep_minutes, disk_gb=args.disk_gb)
        if sub == "disk":
            return _cloud_call(cloud.machine_act, action="disk", name=args.name, disk_gb=args.disk_gb)
        if sub == "list":
            return _cloud_call(lambda: {"machines": cloud.list_machines()})
        if sub == "resize":
            return _cloud_call(cloud.machine_act, action="resize", name=args.name, cpus=args.cpus)
        if sub == "sleep":
            return _cloud_call(cloud.machine_act, action="sleep", name=args.name,
                               sleep_minutes=args.sleep_minutes)
        if sub == "wake":
            return _cloud_call(cloud.machine_act, action="wake", name=args.name)
        if sub == "destroy":
            return _cloud_call(cloud.machine_act, action="destroy", name=args.name)
        if sub == "shell":
            return _cloud_call(cloud.machine_shell, name=args.name)
    if command == "secrets":
        if args.secrets_command == "set":
            return _cloud_call(cloud.secrets_set, machine=args.machine, key=args.key)
        return _cloud_call(cloud.secrets_list, machine=args.machine)
    if command in ("deploy", "factory", "fleet"):
        return _cmd_deploy(args, command)
    return 1


def _cmd_deploy(args, top: str) -> int:
    from . import cloud
    if top == "fleet" and args.fleet_command != "deploy":
        return _cmd_fleet(args)
    if top == "factory":
        sub = args.factory_command
        if sub == "deploy":
            kind, file = "factory", args.file
        elif sub == "list":
            return _cloud_call(lambda: {"machines": cloud.list_machines()})
        elif sub == "logs":
            return _cloud_call(cloud.machine_logs, name=args.name, machine=args.machine)
        elif sub == "open":
            return _cloud_call(cloud.open_machine, name=args.machine or args.name)
        elif sub in ("sleep", "wake"):
            action = "sleep" if sub == "sleep" else "wake"
            return _cloud_call(cloud.machine_act, action=action, name=args.machine or args.name)
        elif sub == "undeploy":
            return _cloud_call(cloud.undeploy_from_machine, kind="factory",
                               name=args.name, machine=args.machine)
        else:
            return 1
    elif top == "fleet":
        kind, file = "fleet", args.file
    else:
        kind, file = "api", args.file
    provider = args.provider
    if provider == "circuitry":
        if args.dry_run:
            print(json.dumps({"status": "dry-run", "provider": provider, "kind": kind,
                              "file": file, "machine": args.machine,
                              "commands": ["circuitflow login (once)"]}))
            return 0
        if kind == "api":
            return _cloud_call(cloud.deploy_to_machine, kind=kind, file=file,
                               machine=args.machine, target=args.target, entry=args.entry)
        return _cloud_call(cloud.deploy_to_machine, kind=kind, file=file, machine=args.machine)
    return _cloud_call(
        cloud.provider_deploy, kind=kind, file=file, provider=provider,
        target=args.target, entry=args.entry, region=args.region, name=args.name,
        namespace=args.namespace, out=args.out, dry_run=args.dry_run,
        force=args.force, offline=args.offline, enterprise=args.enterprise,
        project=args.project, subscription=args.subscription,
        resource_group=args.resource_group, environment=args.environment,
        image=args.image, min_instances=args.min_instances, job=args.job,
        context=args.context, execution_role=args.execution_role,
        task_role=args.task_role, infrastructure_role=args.infrastructure_role,
        network=args.network)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="circuitflow",
        description="Run or inspect a circuitflow Python file standalone.")
    # Undocumented: talk to a local Circuitry dev server instead of staging
    # (e.g. `circuitflow --local machine list`, or --local=http://localhost:3017/wt).
    parser.add_argument("--local", nargs="?", const="http://localhost:3001", default=None,
                        metavar="URL", help=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="command", required=True)

    run_parser = sub.add_parser("run", help="run the file's @flow function")
    run_parser.add_argument("file")
    run_parser.add_argument("--input", default=None,
                            help="JSON input passed to the flow (default {})")
    run_parser.add_argument("--input-file", default=None,
                            help="path to a JSON file with the flow input")
    run_parser.add_argument("--entry", default=None,
                            help="entry function name (default: the @flow, else main)")
    run_parser.add_argument("--no-record", action="store_true",
                            help="do not record the run (default: record to .circuitflow/runs.db)")
    run_parser.add_argument("--record-db", default=None,
                            help="run-record sqlite path (default: $CIRCUITFLOW_RUN_DB or .circuitflow/runs.db)")
    run_parser.add_argument("--park", action="store_true",
                            help="park at the first ui.* call (human approval pause); resume with `circuitflow resume`")
    run_parser.add_argument("--otel", action="store_true",
                            help="emit OpenTelemetry spans/metrics (pip install circuitflow[otel])")

    eval_parser = sub.add_parser("eval", help="evaluate a Python callable over a dataset (CI-friendly)")
    eval_parser.add_argument("file", help="Python file defining the callable to evaluate")
    eval_parser.add_argument("--entry", default=None,
                             help="callable name (default: the @flow function, else main)")
    eval_parser.add_argument("--dataset", "--cases", dest="dataset", default=None,
                             help="JSON, JSONL/NDJSON or CSV eval dataset")
    eval_parser.add_argument("--review", default=None,
                             help="reviewed generation sheet (.csv/.jsonl/.json) to promote to labeled cases")
    eval_parser.add_argument("--inputs", default=None,
                             help="unlabeled inputs (.txt/.json/.jsonl/.csv): generate outputs/review sheet instead of scoring")
    eval_parser.add_argument("--judge", default="exact",
                             choices=["exact", "normalized", "similarity", "token-f1", "llm"],
                             help="how outputs are judged (default exact)")
    eval_parser.add_argument("--threshold", type=float, default=None,
                             help="pass threshold for numeric/rubric scores")
    eval_parser.add_argument("--judge-model", default=None,
                             help="model binding/id for --judge llm")
    eval_parser.add_argument("--rubric", default=None,
                             help="rubric text for --judge llm")
    eval_parser.add_argument("--repeats", type=int, default=1,
                             help="repeat each case N times for reliability metrics")
    eval_parser.add_argument("--retries", type=int, default=0,
                             help="retry count for failing fn calls")
    eval_parser.add_argument("--timeout", type=float, default=None,
                             help="per-call timeout in seconds")
    eval_parser.add_argument("--concurrency", type=int, default=None,
                             help="run cases in parallel (1 = sequential, >1 uses "
                                  "evaluate_async; default from CONFIG['eval']['concurrency'])")
    eval_parser.add_argument("--baseline", default=None,
                             help="baseline report JSON (from --output) to diff against")
    eval_parser.add_argument("--fail-under", type=float, default=None,
                             help="minimum pass rate (0..1) required to exit 0")
    eval_parser.add_argument("--fail-on-regression", action="store_true",
                             help="exit 1 when baseline comparison has regressions")
    eval_parser.add_argument("--output", default=None,
                             help="write report: .json, .xml/.junit or .html")
    eval_parser.add_argument("--otel", action="store_true",
                             help="emit OpenTelemetry spans/metrics for the eval run")

    graph_parser = sub.add_parser("graph", help="inventory marked callables as JSON")
    graph_parser.add_argument("file")

    new_parser = sub.add_parser("new", help="scaffold a runnable flow project")
    new_parser.add_argument("name")
    new_parser.add_argument("--dir", default=".", help="parent directory (default: .)")

    runs_parser = sub.add_parser("runs", help="list recorded runs, newest first")
    runs_parser.add_argument("--record-db", default=None,
                             help="run-record sqlite path (same default as run)")
    runs_parser.add_argument("--limit", type=int, default=20)

    resume_parser = sub.add_parser("resume", help="continue a parked run by replaying answers")
    resume_parser.add_argument("run_id")
    resume_parser.add_argument("--answer", action="append", default=None,
                                 help="one answer as JSON (repeatable, in ui.* call order)")
    resume_parser.add_argument("--file", default=None, help="flow file (default: the recorded one)")
    resume_parser.add_argument("--entry", default=None, help="entry function (default: the recorded one)")
    resume_parser.add_argument("--record-db", default=None,
                                 help="run-record sqlite path (same default as run)")

    schedule_parser = sub.add_parser("schedule", help="run @schedule functions when due (loop; --once for one poll)")
    schedule_parser.add_argument("file")
    schedule_parser.add_argument("--once", action="store_true", help="fire what is due now, then exit")
    schedule_parser.add_argument("--interval", type=float, default=1.0, help="poll interval seconds (loop mode)")
    schedule_parser.add_argument("--catch-up", action="store_true",
                                   help="fire cron jobs missed while the runner was down (once)")
    schedule_parser.add_argument("--schedule-db", default=None,
                                   help="last-firing sqlite path (default: .circuitflow/schedule.db)")
    schedule_parser.add_argument("--no-record", action="store_true", help="do not record firings as runs")
    schedule_parser.add_argument("--record-db", default=None,
                                   help="run-record sqlite path (same default as run)")

    enqueue_parser = sub.add_parser("enqueue", help="queue one flow run for a worker")
    enqueue_parser.add_argument("file")
    enqueue_parser.add_argument("--input", default=None, help="JSON input (default {})")
    enqueue_parser.add_argument("--input-file", default=None, help="path to a JSON input file")
    enqueue_parser.add_argument("--entry", default=None, help="entry function (default: the @flow, else main)")
    enqueue_parser.add_argument("--queue-db", default=None,
                                  help="job queue sqlite path (default: .circuitflow/jobs.db)")

    worker_parser = sub.add_parser("worker", help="process queued jobs (loop; --once for one job)")
    worker_parser.add_argument("--once", action="store_true", help="process one job then exit")
    worker_parser.add_argument("--interval", type=float, default=1.0, help="poll interval seconds (loop mode)")
    worker_parser.add_argument("--queue-db", default=None,
                                 help="job queue sqlite path (default: .circuitflow/jobs.db)")
    worker_parser.add_argument("--no-record", action="store_true", help="do not record worker runs")
    worker_parser.add_argument("--record-db", default=None,
                                 help="run-record sqlite path (same default as run)")

    queue_parser = sub.add_parser("queue", help="run @worker functions on a module's named queues")
    queue_parser.add_argument("file")
    queue_parser.add_argument("--once", action="store_true",
                              help="poll sources and drain claimable items, then exit")
    queue_parser.add_argument("--interval", type=float, default=1.0,
                              help="poll interval seconds (loop mode)")
    queue_parser.add_argument("--queue", action="append", default=None,
                              help="only run workers for this queue (repeatable)")
    queue_parser.add_argument("--lanes", type=int, default=None,
                              help="override every worker's lanes (threads)")
    queue_parser.add_argument("--queue-db", default=None,
                              help="sqlite queue db path (default: .circuitflow/queues.db)")
    queue_parser.add_argument("--no-record", action="store_true",
                              help="do not record worker runs")
    queue_parser.add_argument("--record-db", default=None,
                              help="run-record sqlite path (same default as run)")

    bundle_parser = sub.add_parser("bundle", help="write a runnable deploy directory for a flow file")
    bundle_parser.add_argument("file")
    bundle_parser.add_argument("--target", default="fastapi",
                                 choices=["fastapi", "flask", "starlette", "django", "lambda", "stdlib"],
                                 help="serve dialect for the entrypoint (default: fastapi)")
    bundle_parser.add_argument("--entry", default=None, help="entry function (default: the @flow, else main)")
    bundle_parser.add_argument("--out", default=None, help="output directory (default: ./bundle)")
    bundle_parser.add_argument("--force", action="store_true", help="allow a non-empty output directory")

    inspect_parser = sub.add_parser("inspect", help="show one recorded run with its events")
    inspect_parser.add_argument("run_id")
    inspect_parser.add_argument("--record-db", default=None,
                                help="run-record sqlite path (same default as run)")

    fleet_parser = sub.add_parser("fleet", help="run or inspect a Fleet Manager")
    fleet_sub = fleet_parser.add_subparsers(dest="fleet_command", required=True)
    fleet_serve = fleet_sub.add_parser("serve", help="serve the Fleet Manager UI")
    fleet_serve.add_argument("file", nargs="?", default=None,
                             help="python file defining a FleetManager (default: registry only)")
    fleet_serve.add_argument("--registry", default=None, help="fleet.json server registry")
    fleet_serve.add_argument("--db", default=".circuitflow/fleet.db", help="fleet sqlite path")
    fleet_serve.add_argument("--host", default="127.0.0.1")
    fleet_serve.add_argument("--port", type=int, default=8100)
    fleet_status = fleet_sub.add_parser("status", help="poll factories and print their state")
    fleet_status.add_argument("--registry", default="fleet.json", help="fleet.json server registry")
    fleet_status.add_argument("--db", default=None, help="fleet sqlite path (snapshot view)")
    fleet_status.add_argument("--json", action="store_true")
    fleet_key = fleet_sub.add_parser("key", help="issue a factory key (shown once)")
    fleet_key.add_argument("factory_id")
    fleet_key.add_argument("--db", default=".circuitflow/fleet.db", help="fleet sqlite path")
    fleet_deploy = fleet_sub.add_parser("deploy", help="deploy a Fleet Manager (docs/deploy.md)")
    fleet_deploy.add_argument("file")
    _add_deploy_args(fleet_deploy)

    login_parser = sub.add_parser("login", help="sign in to Circuitry cloud (Google or Apple)")
    login_parser.add_argument("--no-browser", action="store_true", help="print the URL instead of opening it")
    sub.add_parser("logout", help="sign out and forget the token on this machine")
    sub.add_parser("token", help="print the current token (for CIRCUITFLOW_TOKEN in CI/env)")
    sub.add_parser("whoami", help="show the signed-in account")

    machine_parser = sub.add_parser("machine", help="Circuitry cloud machines")
    machine_sub = machine_parser.add_subparsers(dest="machine_command", required=True)
    m_create = machine_sub.add_parser("create", help="create a machine")
    m_create.add_argument("name")
    m_create.add_argument("--cpus", type=int, default=2, choices=[1, 2, 4])
    m_create.add_argument("--sleep", type=int, default=30, dest="sleep_minutes",
                          help="idle minutes before sleep (10, 30 or 60)")
    m_create.add_argument("--disk", type=int, default=0, dest="disk_gb",
                          help="extra drive size in GB, mounted at ~/data (billed on space used)")
    machine_sub.add_parser("list", help="list machines (state, size, cost)")
    m_resize = machine_sub.add_parser("resize", help="change a machine's cores")
    m_resize.add_argument("name")
    m_resize.add_argument("--cpus", type=int, required=True, choices=[1, 2, 4])
    m_sleep = machine_sub.add_parser("sleep", help="put a machine to sleep (use --minutes for the idle window)")
    m_sleep.add_argument("name")
    m_sleep.add_argument("--minutes", type=int, default=None, dest="sleep_minutes")
    m_disk = machine_sub.add_parser("disk", help="attach a drive (stops the machine so the mount applies)")
    m_disk.add_argument("name")
    m_disk.add_argument("--size", type=int, required=True, dest="disk_gb", help="drive size in GB (1-2048)")
    for _act in ("wake", "destroy", "shell"):
        _p = machine_sub.add_parser(_act, help="%s a machine" % _act)
        _p.add_argument("name")

    usage_parser = sub.add_parser("usage", help="account and per-machine usage (credits, spend, rates)")
    usage_parser.add_argument("name", nargs="?", default=None, help="one machine by name")
    usage_parser.add_argument("--all", action="store_true", dest="all_machines",
                              help="every machine's totals (with the account view by default)")

    deploy_parser = sub.add_parser("deploy", help="deploy a workflow as an API (docs/deploy.md)")
    deploy_parser.add_argument("file")
    _add_deploy_args(deploy_parser)

    factory_parser = sub.add_parser("factory", help="deploy or inspect a factory (docs/deploy.md)")
    factory_sub = factory_parser.add_subparsers(dest="factory_command", required=True)
    factory_deploy = factory_sub.add_parser("deploy", help="deploy a factory file")
    factory_deploy.add_argument("file")
    _add_deploy_args(factory_deploy)
    factory_sub.add_parser("list", help="list machines and deployed factories")
    for _act in ("logs", "open", "sleep", "wake", "undeploy"):
        _p = factory_sub.add_parser(_act, help="%s a deployed factory or its machine" % _act)
        _p.add_argument("name")
        _p.add_argument("--machine", default=None)

    open_parser = sub.add_parser("open", help="open a machine's board/app URL (wakes it if asleep)")
    open_parser.add_argument("name", nargs="?", default=None)

    # `circuitflow finetune ...` delegates to the optional fine-tuning package.
    finetune_parser = sub.add_parser(
        "finetune", add_help=False,
        help="fine-tune an open model (needs the fine-tuning extra)",
    )
    finetune_parser.add_argument("ft_args", nargs=argparse.REMAINDER)

    models_parser = sub.add_parser("models", help="model versions, aliases and promotion history (local ledger)")
    models_sub = models_parser.add_subparsers(dest="models_command", required=True)
    m_list = models_sub.add_parser("list", help="list registered models and their aliases")
    m_list.add_argument("--state-db", default=None, help="state sqlite path (default: $CIRCUITFLOW_STATE_DB or .circuitflow/state.db)")
    m_list.add_argument("--json", action="store_true")
    m_show = models_sub.add_parser("show", help="show one model version, scorecard and binding")
    m_show.add_argument("name", help="name or name@alias / name@version")
    m_show.add_argument("--version", type=int, default=None)
    m_show.add_argument("--state-db", default=None)
    m_show.add_argument("--json", action="store_true")
    m_promote = models_sub.add_parser("promote", help="point an alias (prod, staging, ...) at a version")
    m_promote.add_argument("name", help="name or name@version")
    m_promote.add_argument("--to", "--alias", dest="to", default="prod", help="alias (default: prod)")
    m_promote.add_argument("--version", type=int, default=None)
    m_promote.add_argument("--by", default=None, help="who is promoting (audit)")
    m_promote.add_argument("--note", default="", help="promotion note (audit)")
    m_promote.add_argument("--state-db", default=None)
    m_promote.add_argument("--json", action="store_true")
    m_rollback = models_sub.add_parser("rollback", help="move an alias back to its previous version")
    m_rollback.add_argument("name")
    m_rollback.add_argument("--to", "--alias", dest="to", default="prod", help="alias (default: prod)")
    m_rollback.add_argument("--by", default=None)
    m_rollback.add_argument("--note", default="")
    m_rollback.add_argument("--state-db", default=None)
    m_rollback.add_argument("--json", action="store_true")
    m_history = models_sub.add_parser("history", help="promotion and rollback history")
    m_history.add_argument("name")
    m_history.add_argument("--alias", default=None)
    m_history.add_argument("--state-db", default=None)
    m_history.add_argument("--json", action="store_true")

    pricing_parser = sub.add_parser("pricing", help="model price table (input/output per million tokens)")
    pricing_sub = pricing_parser.add_subparsers(dest="pricing_command", required=True)
    p_list = pricing_sub.add_parser("list", help="list prices")
    p_list.add_argument("--state-db", default=None)
    p_list.add_argument("--json", action="store_true")
    p_show = pricing_sub.add_parser("show", help="show one model's price")
    p_show.add_argument("model")
    p_show.add_argument("--state-db", default=None)
    p_show.add_argument("--json", action="store_true")
    p_set = pricing_sub.add_parser("set", help="set/override a model price")
    p_set.add_argument("model")
    p_set.add_argument("--input", type=float, required=True, help="input rate per unit (default million tokens)")
    p_set.add_argument("--output", type=float, required=True, help="output rate per unit (default million tokens)")
    p_set.add_argument("--cache-read", type=float, default=0.0)
    p_set.add_argument("--cache-write", type=float, default=0.0)
    p_set.add_argument("--currency", default="USD")
    p_set.add_argument("--unit", type=int, default=1_000_000)
    p_set.add_argument("--source", default="user")
    p_set.add_argument("--effective-date", default="")
    p_set.add_argument("--state-db", default=None)
    p_set.add_argument("--json", action="store_true")

    state_parser = sub.add_parser("state", help="inspect/export the local MLOps ledger")
    state_sub = state_parser.add_subparsers(dest="state_command", required=True)
    s_show = state_sub.add_parser("show", help="ledger path, counts and active aliases")
    s_show.add_argument("--state-db", default=None)
    s_show.add_argument("--json", action="store_true")
    s_export = state_sub.add_parser("export", help="export models, versions, evals and prices as JSON")
    s_export.add_argument("--state-db", default=None)
    s_export.add_argument("--json", action="store_true", help="JSON output (the default; accepted for symmetry)")

    secrets_parser = sub.add_parser("secrets", help="machine secrets (docs/deploy.md)")
    secrets_sub = secrets_parser.add_subparsers(dest="secrets_command", required=True)
    s_set = secrets_sub.add_parser("set", help="set a secret on a machine (prompted value)")
    s_set.add_argument("machine")
    s_set.add_argument("key")
    s_list = secrets_sub.add_parser("list", help="list secret names on a machine (values never shown)")
    s_list.add_argument("machine")

    services_parser = sub.add_parser("services", help="the service catalog: list / search / probe / describe")
    services_sub = services_parser.add_subparsers(dest="services_command", required=True)
    services_sub.add_parser("list", help="list every service id the catalog can resolve (offline-aware)")
    sv_search = services_sub.add_parser("search", help="fuzzy-match service ids by name / alias / brand")
    sv_search.add_argument("query", nargs="?", default="")
    sv_probe = services_sub.add_parser("probe", help="is a service reachable with these credentials?")
    sv_probe.add_argument("name")
    sv_probe.add_argument("--token-env", default=None, help="env var holding the credential")
    sv_probe.add_argument("--allow-private", action="store_true",
                          help="permit a private/intranet host (user-defined services)")
    sv_describe = services_sub.add_parser("describe", help="show a service's operations + auth scheme")
    sv_describe.add_argument("name")

    args = parser.parse_args(argv)
    if getattr(args, "local", None):
        os.environ["CIRCUITFLOW_LOCAL"] = args.local
    try:
        from .telemetry import auto_configure_from_env
        auto_configure_from_env()
    except Exception as exc:
        from .debuglog import get_logger
        get_logger("cli").warning("telemetry auto-config failed: %s", exc)
    if args.command == "run":
        return _cmd_run(args)
    if args.command == "eval":
        return _cmd_eval(args)
    if args.command == "new":
        return _cmd_new(args)
    if args.command == "runs":
        return _cmd_runs(args)
    if args.command == "inspect":
        return _cmd_inspect(args)
    if args.command == "resume":
        return _cmd_resume(args)
    if args.command == "schedule":
        return _cmd_schedule(args)
    if args.command == "enqueue":
        return _cmd_enqueue(args)
    if args.command == "worker":
        return _cmd_worker(args)
    if args.command == "queue":
        return _cmd_queue(args)
    if args.command == "bundle":
        return _cmd_bundle(args)
    if args.command == "services":
        return _cmd_services(args)
    if args.command in ("login", "logout", "token", "whoami", "machine", "deploy", "factory", "open", "secrets", "usage"):
        return _cmd_cloud(args)
    if args.command == "models":
        return _cmd_models(args)
    if args.command == "pricing":
        return _cmd_pricing(args)
    if args.command == "state":
        return _cmd_state(args)
    if args.command == "finetune":
        try:
            from circuitflow_finetune.__main__ import main as _finetune_main
        except ImportError:
            print(
                "circuitflow finetune needs the fine-tuning extra: pip install 'circuitflow[finetune]'",
                file=sys.stderr,
            )
            return 2
        return _finetune_main(args.ft_args)
    if args.command == "fleet":
        if args.fleet_command == "deploy":
            return _cmd_deploy(args, "fleet")
        return _cmd_fleet(args)
    return _cmd_graph(args)


if __name__ == "__main__":
    raise SystemExit(main())
