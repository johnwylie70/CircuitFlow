# Portable models

A fine-tuned model in CircuitFlow is a **portable artifact, not a hosted
endpoint**. Training produces one bundle; `deploy` fans it out to wherever the
model needs to run — a server rack, a laptop, a container, a small box, or a
browser tab.

```text
training bundle
   outputs/            LoRA/PEFT adapter + trainer state
   report.json         scorecard (fit + held-out), lineage
   model-card.md       base, recipe, data card, metrics, licence notes
        │
        ├── serve from Ollama / llama.cpp server / vLLM
        ├── GGUF (q4–q8) — one binary on any CPU, x86 or ARM
        ├── in-process provider — no separate server at all
        └── WASM / WebGPU bundle — runs in the browser
```

The tuned model is registered like any other binding in
`CONFIG["models"]`; flows, `@agent`, stations and evals call it the same way
they call anything else ([Models](models.md)).

---

**Package vs deploy:** `job.package(target=...)` only **writes artifacts/scripts
to `out/` on this machine** — it does not upload or start anything.
`job.deploy(destination, ...)` does the sending/running: `"huggingface"` uploads
the adapter, merged weights or a GGUF (+ model card); `"local"` starts a local
server. SSH/cloud deployment is not automated yet — package and copy/upload.

## What each target gives you

| Target | Runtime | Typical use | Notes |
|---|---|---|---|
| `transformers` | built-in HF + PEFT server (`hfserver`) | any machine with torch, incl. Windows | loads the base model + adapter directly; local script generated |
| `gguf` variants (`q4_k_m`…`q8_0`) | llama.cpp converter + `llama-quantize`, served by llama-server/Ollama/WASM | CPU / on-device, consumer GPU, browser | each variant carries its own held-out scorecard; `package(target=..., quant="auto")` picks by target + score |
| `merged` | merged HF weights | ship one standalone model, no adapter | merges LoRA into the base (`torch` + `peft`); large but portable |
| `vllm` | vLLM / TGI | GPU production, many concurrent callers | highest throughput; adapters optionally kept separate |
| `ollama` | Ollama | local dev, a team box | imports GGUF; native API already supported |
| `llamacpp` | `llama.cpp` server | any CPU server, container, small on-device box | single binary; OpenAI-compatible; quantised q4–q8 |
| `wasm` | llama.cpp compiled to WASM (`wllama`), WebGPU where available | browser, offline, embedded demos | reuses Circuitry's existing WASM runtime; static assets, no server |
| `in-process` | `llama-cpp-python` / transformers embedded | a CircuitFlow app with nothing else deployed | no network hop, no service to run |

Choose the package target at packaging time, not training time — the same
artifact feeds all of them:

```python
job.package(target="transformers")       # serve base+adapter with torch (any OS)
job.package(target="merged")             # standalone merged weights
job.package(target="ollama")             # Modelfile + chosen GGUF
job.package(target="llamacpp", quant="q4_k_m")
job.package(target="wasm", out="site")   # writes site/models/<name>/...
```

Then deploy:

```python
job.deploy("huggingface", repo="acme/triage", kind="adapter", private=True)  # upload
server = job.deploy("local", runtime="transformers", port=8080)              # run here
server.stop()
```

---

## Browser (WASM / WebGPU)

The browser target is a **static bundle + loader**, not a compiled model per
call. The clean path is llama.cpp compiled to WebAssembly (`wllama`), which
consumes GGUF directly and can load a **LoRA adapter on top of a quantised
base** — so the package is:

```text
models/support-triage/
  manifest.json         capabilities, context, scorecard, lineage
  adapter.gguf          a few MB — the tuned delta
  base/…                shared, cached base GGUF (q4) from the catalog
  loader.js             thin adapter over the existing WASM runtime
```

- **Shared base, tiny adapter.** The base GGUF is cached by the browser
  (Cache API) and reused across tuned models; only the adapter ships per model.
- **WebGPU when present, WASM SIMD/threads otherwise.** Both run from the
  same bundle; the loader picks the fastest available path.
- **No server, no upload, no network.** Domain data and queries stay on the
  device — the model is just a file the page loads.
- **Same scorecard.** Quantisation is lossy, so the gate can be re-run on the
  exported artifact and the result travels in `manifest.json`. If q4 drops
  below the gate, bump to q5/q8 or keep it server-side; the metadata says which
  one you're looking at.

The loader exposes the same chat/complete surface CircuitFlow's model layer
expects, so a flow running in Pyodide/WASM Python can call a portable model
like any other provider.

---

## Capability metadata

Not every target supports the same things. The manifest records what the
exported artifact can do, so the registry can answer "where can this run?":

```jsonc
{
  "name": "support-triage",
  "base": {"id": "qwen3-8b", "revision": "…"},
  "format": "gguf", "quant": "q4_k_m",
  "size_mb": 4680,
  "context": 8192,
  "tools": false,               // tool-call / grammar-constrained output support
  "structured_output": false,
  "devices": ["cpu", "wasm"],
  "scorecard": {"held_out": 0.88, "baseline": 0.63, "artifact": "q4_k_m"},
  "lineage": {
    "dataset_hash": "…", "recipe": "sft/1", "image_digest": "…",
    "trained_on": "circuit:gpu-pool", "eval_suite": "evals/support.csv"
  }
}
```

A small task model — classification, triage, extraction, tone, routing — fits
the browser and CPU targets comfortably (roughly 0.5–4B at q4). Long tool-using
agents usually stay on `llamacpp`/`vllm`; the manifest makes that explicit
instead of failing in the field.

---

## Why this is a differentiator

Most fine-tuning stacks stop at a checkpoint on a hosted endpoint. A tuned
CircuitFlow model is a folder you can copy: weights, tokenizer, manifest,
scorecard. It runs wherever the work is — including devices with no server and
networks with no internet — and the eval gate that proved it is attached to
it.

That also makes **task models as components** practical: a tuned classifier or
router that replaces an API call becomes a small portable asset in a flow,
runnable in Circuitry, in a page, or on a tiny server.

---

## Extend and integrate

- **Where it runs** — browser/CPU targets suit small, narrow models; larger
  context windows and concurrency live on `llamacpp`/`vllm`/`transformers`.
  Check the manifest's `tools`/`structured_output`/`devices` before choosing a
  target; `custom` commands and your own OpenAI-compatible endpoint cover any
  other runtime.
- **Quantisation** — each exported variant carries its own measured scorecard;
  pass `judge=`/custom predictors to `evaluate_variant` for your own metric.
- **Licences and model cards** — weights keep their licences; the model card
  records the base licence alongside yours, and you can extend it before
  publishing to Hugging Face.
- **Registry/versioning** — packaging registers a version + binding in the
  local state ledger by default; replace the `StateStore` to sync to your own
  registry ([MLOps coverage](mlops.md)).

---

## See also

- [Fine-tuning a model](fine-tuning.md) — recipes, targets, scorecard gate
- [Training data](training-data.md) — records, builders, data card
- [Models](models.md) — bindings, providers, local servers
- [Serving APIs & workers](serving.md) — exposing workflows over HTTP
