# From Hugging Face to a browser chat: download → fine-tune → test

One story end to end: download a small base model, teach it the Nimbus Home
product facts, export a GGUF, and ask it a product question in the browser chat
(the screenshot model). Each step shows Python and the matching CLI.

```bash
pip install "circuitflow[finetune]"
```

## 1. Download the base model

The base model knows nothing about Nimbus Home — that's what fine-tuning adds.

**Python**

```python
from circuitflow_finetune import download_model

ref = download_model("HuggingFaceTB/SmolLM2-135M-Instruct", dest="models/smollm2-135m")
print(ref["path"])
```

**CLI**

```bash
circuitflow finetune download HuggingFaceTB/SmolLM2-135M-Instruct --dest models/smollm2-135m
circuitflow finetune search "qwen3*"     # find models in the catalog + Hugging Face
```

GGUF downloads are for running a quantized model; fine-tuning starts from the
standard weights. Gated models need the licence accepted + `HF_TOKEN`.

## 2. Fine-tune it on the example company's facts

For this walkthrough the company is **Nimbus Home** — a made-up home-products
company, not an AI term — and its fictional product is the AeroPump 200. The
dataset is ordinary question → answer rows
([`examples/finetune/nimbus_facts.csv`](../examples/finetune/nimbus_facts.csv), 12 facts):

```csv
name,input,expected
q1,How long is the warranty on the AeroPump 200?,The AeroPump 200 has a 2-year warranty.
q2,What is the return window for the AeroPump 200?,You can return the AeroPump 200 within 60 days.
q5,What filter part number does the AeroPump 200 use?,Use replacement filter part FP-200.
```

**Python**

```python
from circuitflow_finetune import fine_tune

job = fine_tune(
    "nimbus-assistant",
    "examples/finetune/nimbus_facts.csv",
    kind="evals",
    base=ref["path"],              # the model from step 1
    recipe="sft",
    holdout=0.0,                   # teach all 12 facts; use holdout>0 for real evals
    system="You are Nimbus Home's product assistant. Answer product questions accurately and concisely.",
    out=".circuitflow/finetune/nimbus-assistant",
    hyperparams={"epochs": 4, "batch_size": 1, "grad_accum": 2, "max_seq_len": 96,
                 "rank": 16, "alpha": 32, "learning_rate": 3e-4},
)

print(job.plan())
job.run()                          # ~14 s, 48 steps on a Mac (remote GPU: runner="ssh://user@gpu-box")
```

**CLI**

```bash
circuitflow finetune plan --name nimbus-assistant --data examples/finetune/nimbus_facts.csv \
    --base models/smollm2-135m --holdout 0 \
    --system "You are Nimbus Home's product assistant. Answer product questions accurately and concisely." \
    --bundle .circuitflow/finetune/nimbus-assistant
circuitflow finetune run .circuitflow/finetune/nimbus-assistant
```

Training pairs each question with its answer inside the model's chat template
and writes a small adapter. The adapter is the product knowledge — nothing is
stuffed into the chat prompt at answer time.

## 3. Optional: embed a small model in a browser chat

This step is optional — it shows the **in-browser (on-device)** option: a
static page with the model running in WebAssembly. If you are aiming at bigger
models on servers, skip ahead to §4 (evals) and §5 (server deployment).

**Python**

```python
job.export_quant("gguf:q4_k_m")   # merges adapter + base, quantizes (~105 MB)
job.package(
    target="wasm", out="site", quant="auto", chat=True,
    title="Nimbus product assistant · tuned SmolLM2 135M",
    vendor_wllama=True,            # offline runtime; omit to use the CDN
)
```

**CLI**

```bash
circuitflow finetune export .circuitflow/finetune/nimbus-assistant --quant gguf:q4_k_m
circuitflow finetune package .circuitflow/finetune/nimbus-assistant --target wasm \
    --out site --chat --vendor-wllama --title "Nimbus product assistant · tuned SmolLM2 135M"
```

Serve and open the chat:

```bash
circuitflow finetune chat site/models/nimbus-assistant --port 8080
# open http://127.0.0.1:8080/
# ask: "How long is the warranty on the AeroPump 200?"
# → "The AeroPump 200 has a 2-year warranty."
```

![Reference browser chat: the tuned SmolLM2 135M answers a learned Nimbus warranty question locally via wllama](assets/browser-chat.png)

- The chat inherits `system=` from training; pass `system_prompt=` to override it.
- `site/` is a static folder: host it anywhere or embed it with an iframe. No
  Python runs in the browser; wllama (WebAssembly) loads the GGUF and answers locally.
- Order lookups and refunds are **tools** (`@tool` / `@agent` / `@harness`), not
  fine-tuning. Fine-tune product facts, policies, routing codes, tone, formats.
- For real company data keep `holdout>0` and compare with `job.evaluate()` /
  `job.evaluate_variants()` so the scorecard proves retained knowledge.

## 4. Test it with evals

The Nimbus demo taught all 12 facts (`holdout=0`). For a real task, hold out
cases and let the scorecard compare base vs tuned on answers the model never saw,
then score each exported quant on the same split:

```python
job = fine_tune(
    "support-routing",
    "examples/finetune/support_evals.csv",
    base="Qwen/Qwen3-4B",
    holdout=0.2,
    system="Return one routing code for the ticket.",
    out=".circuitflow/finetune/support-routing",
)
job.run()                          # remote GPU: runner="ssh://user@gpu-box"
print(job.evaluate())              # starts base + tuned servers, scores held-out, stops them

job.export_quants(["gguf:q4_k_m", "gguf:q8_0"])
job.evaluate_variants()
print(job.variant_table())
```

```text
scorecard · held-out n=48  base 0.00 -> tuned 1.00  PROMOTE
variant   format   size GB   held-out
q4_k_m    gguf       2.33    1.00
q8_0      gguf       4.33    1.00
```

## 5. Package locally, then deploy

Two separate steps (same meaning as CircuitFlow's own `deploy`):
**`job.package(...)` writes artifacts into a folder** — it doesn't upload or
start anything. **`job.deploy(destination, ...)` actually sends/runs it** —
to the Hugging Face Hub, or as a local server.

### Package for a runtime

```python
job.package(target="vllm", out="deploy")          # serve.sh (base + LoRA) for a GPU box
job.package(target="merged", out="deploy")        # full merged HF weights for any HF host
job.export_quants(["gguf:q5_k_m", "gguf:q8_0"])
job.evaluate_variants()
job.package(target="llamacpp", quant="auto", out="deploy")   # GGUF + serve.sh
job.package(target="ollama", quant="auto", out="deploy")     # Modelfile + GGUF
job.package(target="transformers", out="deploy")             # serve.sh for the torch server
job.package(target="wasm", out="site", chat=True)            # static browser chat
```

| Target | Files in `out/models/<name>/` | Run it with |
|---|---|---|
| `transformers` | base + adapter, `serve.sh` | `bash serve.sh` on any torch machine |
| `merged` | standalone HF weights (`merged/`) | `vllm serve merged/`, TGI, or any HF host |
| `vllm` | `serve.sh` using base + LoRA | `bash serve.sh` on a CUDA/ROCm GPU machine |
| `llamacpp` | selected `model-<quant>.gguf` + `serve.sh` | `bash serve.sh` (`llama-server`) |
| `ollama` | `Modelfile` + chosen GGUF | `ollama create -f Modelfile` |
| `wasm` | static chat page + GGUF (+ `wllama/`) | `finetune chat …` or any static host |

### Deploy: local server or Hugging Face Hub

```python
# 1) run a local OpenAI-compatible server (call .stop() or use `with job.serve(...)`)
server = job.deploy("local", runtime="transformers", port=8080)
print(server.base_url)
server.stop()

# 2) push to Hugging Face Hub (adapter | merged | gguf), private by default
job.deploy("huggingface", repo="acme/nimbus-assistant", kind="adapter", private=True)
```

```bash
circuitflow finetune deploy .circuitflow/finetune/nimbus-assistant --to huggingface \
    --repo acme/nimbus-assistant --kind adapter
```

`kind="adapter"` uploads the small PEFT adapter; `"merged"` uploads standalone
weights; `"gguf"` (with `quant="q4_k_m"`) uploads the selected GGUF. A README
model card with base, scorecard and lineage is generated. Needs `HF_TOKEN` with
write access. Check it first without uploading anything:
`circuitflow finetune hub-check --repo acme/nimbus-assistant` (read-only whoami +
repo check).

**Other machines / clouds:** SSH training (`runner="ssh://user@gpu-box"`) works
and fetch the adapter back, but serving on that host, AWS/GCP/Azure and rented
GPUs are not automated yet — copy the packaged folder or upload `merged/`/GGUF
and run it with that host's runtime:

```bash
rsync -a deploy/models/nimbus-assistant/ user@gpu-box:/opt/models/nimbus-assistant/
ssh user@gpu-box "cd /opt/models/nimbus-assistant && bash serve.sh"
```

## Next

- [Fine-tuning reference](fine-tuning.md) — recipes, scorecards, quant variants, targets
- [Portable models](portable-models.md) — quants, deploy paths, browser notes
- [Training data](training-data.md) — dataset shapes and builders
