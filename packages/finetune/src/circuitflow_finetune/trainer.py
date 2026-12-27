"""Trainer entry point used by runners (local or remote/container).

    python -m circuitflow_finetune.trainer --bundle ./support-triage

Reads ``job.json``, trains with the installed backend, writes
``outputs/report.json``. Backend selection and events are the same as
``FineTuneJob.run()``.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, Mapping, Optional

from .backends import Backend, choose_backend

EventFn = Callable[[Mapping[str, Any]], None]


def _fmt_seconds(seconds: float) -> str:
    seconds = float(seconds)
    if seconds >= 3600:
        return "%dh %dm" % (int(seconds // 3600), int((seconds % 3600) // 60))
    if seconds >= 60:
        return "%dm %ds" % (int(seconds // 60), int(seconds % 60))
    return "%.1fs" % seconds


def _sha1_file(path: Path) -> str:
    digest = hashlib.sha1()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def train_bundle(
    bundle_dir: Any,
    *,
    backend: Optional[Backend] = None,
    on_event: Optional[EventFn] = None,
) -> Dict[str, Any]:
    """Train the bundle with the chosen (or best installed) backend."""
    bundle = Path(bundle_dir)
    job_path = bundle / "job.json"
    if not job_path.exists():
        raise FileNotFoundError("not a fine-tune bundle (no job.json): %s" % bundle)
    job = json.loads(job_path.read_text(encoding="utf-8"))
    recipe = job.get("recipe", "sft")
    if recipe not in ("sft", "domain", "dpo"):
        raise ValueError("unknown recipe %r" % recipe)

    active = backend or choose_backend()
    if not active.available():
        raise RuntimeError("backend %r is not available in this environment" % active.name)
    started = time.perf_counter()
    if on_event is not None:
        on_event({"stage": "train", "event": "start", "backend": active.name, "base": job.get("base")})
    result = active.train(job, bundle, on_event)
    duration = round(time.perf_counter() - started, 2)
    result.setdefault("duration_seconds", duration)
    report: Dict[str, Any] = {
        "status": "trained",
        "finished_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "duration_seconds": duration,
        "name": job.get("name"),
        "base": job.get("base"),
        "recipe": recipe,
        "training": result,
        "lineage": {
            "dataset_sha1": job.get("dataset_sha1"),
            "recipe_version": "1",
            "base": job.get("base"),
            "target": job.get("target"),
        },
    }
    outputs = bundle / "outputs"
    outputs.mkdir(parents=True, exist_ok=True)
    (outputs / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    if on_event is not None:
        on_event({"stage": "train", "event": "done", "report": str(outputs / "report.json"),
                  "duration_seconds": duration})
    return report


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m circuitflow_finetune.trainer")
    parser.add_argument("--bundle", required=True, help="bundle directory (contains job.json)")
    parser.add_argument("--json", action="store_true", help="emit events as NDJSON")
    args = parser.parse_args(argv)

    def emit(event: Mapping[str, Any]) -> None:
        if args.json:
            print(json.dumps(event, ensure_ascii=False), flush=True)
        elif event.get("stage") == "train" and event.get("line"):
            print(event["line"], flush=True)
        elif event.get("event") in ("start", "done"):
            if event.get("event") == "start":
                print("[train] starting · %s · %s" % (event.get("backend"), event.get("base")), flush=True)
            else:
                print(
                    "[train] done · %s%s"
                    % (event.get("report"), (" · " + _fmt_seconds(event["duration_seconds"])) if event.get("duration_seconds") is not None else ""),
                    flush=True,
                )
        elif "step" in event:
            extra = ""
            if event.get("elapsed_seconds") is not None:
                extra = " · %s" % _fmt_seconds(event["elapsed_seconds"])
                if event.get("eta_seconds") is not None:
                    extra += " (eta %s)" % _fmt_seconds(event["eta_seconds"])
            print(
                "[train] epoch %s/%s · step %s/%s · loss %s%s"
                % (event.get("epoch"), event.get("epochs"), event.get("step"), event.get("total_steps"), event.get("loss"), extra),
                flush=True,
            )

    try:
        report = train_bundle(args.bundle, on_event=emit)
    except Exception as exc:  # noqa: BLE001 - CLI surface
        print("error: %s" % exc, file=sys.stderr)
        return 2
    print("[done] %s" % report.get("status"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
