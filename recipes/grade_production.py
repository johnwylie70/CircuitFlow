"""Grade what production actually did: sample recent runs, capture their
events as eval cases, merge them into the dataset, and alert when the
pile grows. The offline end of the loop — `evaluate(...)` scores the
dataset in CI; this keeps it honest about production.

    python recipes/grade_production.py                  # one pass, errors only
    PRODUCTION_EVALS=evals/prod.jsonl python recipes/grade_production.py

`label=` maps a run's output to `expected` when a trusted source exists
(a human resolution, a downstream confirmation); without it the captures
are unlabeled candidates for `generate`/`load_review`. Wire `grade()`
through `@schedule` to run it on a timer.
"""
import os

from circuitflow.evalkit import cases_from_events, load_cases, merge_cases, save_cases
from circuitflow.runstore import SqliteRunStore, recent_runs

DATASET = os.environ.get("PRODUCTION_EVALS", "evals/production.jsonl")
ALERT_AT = 20  # new captures in one pass that warrant a look before gating


def grade(store_path: str = ".circuitflow/runs.db", *, hours: float = 24.0,
          sample: float = 0.1, label=None, only_errors: bool = True) -> int:
    """One grading pass; returns the number of new cases captured."""
    store = SqliteRunStore(store_path)
    runs = recent_runs(store, hours=hours, sample=sample,
                       where=(lambda run: run.get("status") == "error")
                       if only_errors else None)
    new = []
    for run in runs:
        args = run["args"] or []
        # the record stores positional args; a one-argument flow's input is args[0]
        new += cases_from_events(run["events"],
                                 args=args[0] if len(args) == 1 else args,
                                 label=label)
    if not new:
        print("no new captures (%d runs in window)" % len(runs))
        return 0
    existing = load_cases(DATASET) if os.path.exists(DATASET) else []
    merged = merge_cases(existing, new)
    parent = os.path.dirname(DATASET)
    if parent:
        os.makedirs(parent, exist_ok=True)
    save_cases(DATASET, merged)
    print("graded %d captures from %d production runs -> %s (%d cases)"
          % (len(new), len(runs), DATASET, len(merged)))
    if len(new) >= ALERT_AT:
        print("ALERT: %d new captures — review the batch before gating on it"
              % len(new))
    return len(new)


if __name__ == "__main__":
    grade()
