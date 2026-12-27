"""Fine-tune a domain routing model from evals, then use it from CircuitFlow.

    pip install "circuitflow[finetune]"      # or: pip install -e packages/finetune
    python examples/finetune/triage.py       # plan -> train -> score
    python examples/finetune/triage.py serve # run the tuned model locally

The dataset is 240 support tickets labelled with a company's own routing codes
(FIN-REFUND, SEC-ACCESS, ...). The base model cannot know the mapping; the
tuned model learns it, is scored on a held-out split, and is served as a normal
model binding for @agent / workflows.
"""

from __future__ import annotations

import sys
from pathlib import Path

from circuitflow_finetune import fine_tune

HERE = Path(__file__).resolve().parent
BUNDLE = HERE / ".circuitflow" / "support-routing"


def make_job():
    return fine_tune(
        "support-routing",
        HERE / "support_evals.csv",
        kind="evals",
        base="Qwen/Qwen3-4B",          # or "auto" to pick by hardware
        recipe="sft",
        holdout=0.2,
        seed=7,
        out=BUNDLE,
        hyperparams={"epochs": 3, "batch_size": 1, "grad_accum": 8,
                     "max_seq_len": 96, "rank": 16, "alpha": 32,
                     "learning_rate": 1e-4},
    )


def train_and_score():
    job = make_job()
    print(job.plan())
    result = job.run()
    print("trained in %.1fs" % result["training"]["duration_seconds"])
    print(job.evaluate(max_tokens=24))


def use_in_a_flow():
    """Point CircuitFlow at the local server and call it like any model."""
    from circuitflow import models

    job = fine_tune("support-routing", HERE / "support_evals.csv", kind="evals", out=BUNDLE)
    with job.serve(runtime="auto") as server:
        binding = server.config("support-routing")
        model = models.make("support-routing", config=binding)
        reply = model.complete([{"role": "user", "content": "I was charged twice for order #4821."}])
        print("routing:", reply.text)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "serve":
        use_in_a_flow()
    else:
        train_and_score()
