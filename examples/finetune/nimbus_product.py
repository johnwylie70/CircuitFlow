"""Teach a small open model product facts, export it, and chat in the browser.

Nimbus Home is a made-up example company (its product is the fictional
AeroPump 200) used throughout the "Hugging Face to browser chat" guide:
12 synthetic product/service facts (AeroPump 200 warranty, filters, app
support, Care+ pricing, firmware steps, ...) are fine-tuned into
SmolLM2-135M-Instruct (~14 s on a Mac), merged, exported to GGUF q4_k_m and
served with a self-contained browser chat page.

    python examples/finetune/nimbus_product.py
    circuitflow finetune chat site/models/nimbus-assistant --port 8080

Then ask: "How long is the warranty on the AeroPump 200?"
"""

from __future__ import annotations

from pathlib import Path

from circuitflow_finetune import fine_tune

HERE = Path(__file__).resolve().parent
SYSTEM = "You are Nimbus Home's product assistant. Answer product questions accurately and concisely."

job = fine_tune(
    "nimbus-assistant",
    HERE / "nimbus_facts.csv",
    kind="evals",
    base="HuggingFaceTB/SmolLM2-135M-Instruct",
    recipe="sft",
    holdout=0.0,          # knowledge demo: all 12 facts are taught (use holdout>0 for evaluation)
    system=SYSTEM,
    out=".circuitflow/finetune/nimbus-assistant",
    hyperparams={"epochs": 4, "batch_size": 1, "grad_accum": 2, "max_seq_len": 96,
                 "rank": 16, "alpha": 32, "learning_rate": 3e-4},
)

if __name__ == "__main__":
    print(job.plan())
    result = job.run()
    print("trained in %.1fs" % result["duration_seconds"])
    variant = job.export_quant("gguf:q4_k_m")
    print("GGUF:", variant.path, variant.size_gb, "GB")
    job.package(
        target="wasm", out="site", quant="auto", chat=True,
        title="Nimbus product assistant · tuned SmolLM2 135M",
        vendor_wllama=True,
    )
    print("Done. Serve the chat with: circuitflow finetune chat site/models/nimbus-assistant --port 8080")
