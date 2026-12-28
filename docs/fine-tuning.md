# Fine-tuning a model

**Give your company its own model.** Most companies run the same general-purpose
models as everyone else and try to steer them with prompts. A **bespoke
model** — an open model trained on your data — knows your domain, gets
your formats and labels right, speaks in your voice, and carries your reference
material in its weights. It is yours: it runs on your servers, your laptop, or
a browser tab, and your data never has to leave your control.

CircuitFlow makes fine-tuning an ordinary step in building workflows. Evals
show where the general model falls short; fine-tuning turns that gap into a
model that is better at the work *your company* cares about, measured on the
same evals and deployed wherever you need it.

The loop is one sentence: **your evals become the dataset, the model trains on
the compute you already have, a held-out scorecard proves it improved, and the
result is a model your flows call like any other.**

```text
write evals (cases + judges)
        │
   run against the model ──► passes? done
        │ fails
        ▼
   cheap fixes: prompt tweaks / few-shot / a different binding
        │ still failing — the gap is in the weights, not the instructions
        ▼
   fine-tune an open model on your data
        │
   re-run the SAME evals on the held-out split ──► scorecard
        │ better?  register → serve → @agent(model="support-triage")
```

---

## Why a bespoke model

- **Better at the work you care about.** Trained on your tickets, manuals,
  forms, code and corrections — not the average of the internet.
- **Self-hosted and portable.** Weights, scorecard and lineage are local files. No
  vendor endpoint to depend on, no price change or shutdown that takes your
  model with it.
- **Your data stays local.** Train on local or self-hosted compute, serve on
  self-hosted infrastructure; for many teams the model never needs to call an external API.
- **Cheaper at scale.** A tuned small model that passes *your* evals can
  replace a frontier API call in every run — and on a CPU or in a browser
  there is no inference bill at all.
- **Runs anywhere.** A GPU server, a container on a CPU box, a laptop, a
  browser via WebAssembly, an air-gapped network — the same artifact.
- **Consistent by construction.** Format, labels and tone live in the weights
  instead of a long instruction re-explained on every call.
- **Proven, not promised.** The held-out scorecard shows base vs tuned before
  anything goes live.

---

## Scenarios companies fine-tune for

| Scenario | What you bring | What the tuned model gives you | Where it runs |
|---|---|---|---|
| **Support desk: triage and replies** | resolved tickets and approved replies | routes and labels tickets, drafts answers in the desk's tone, picks up escalation patterns | Ollama / CPU server / in-process |
| **Publisher or knowledge owner** | books, manuals, reference corpus | a model that carries the reference and answers in the publisher's voice — not just a search box over it | GPU server / cluster |
| **Regulated paperwork** | forms, contracts, claims and their labelled fields | consistent extraction, classification and review against your definitions | self-hosted / air-gapped |
| **Field and offline work** | service manuals, work orders, past fixes | a small assistant that works with no network at all | laptop, device, browser (WASM) |
| **High-volume narrow task** | eval cases or labelled examples | a tiny classifier, extractor or router that replaces a frontier API call at lower cost and latency | any server, in-process, browser |
| **Brand and product voice** | approved copy, support macros, docs | consistent phrasing, tone and terminology in generated content | wherever the workflow runs |
| **Regional market** | local-language tickets and docs | a model fluent in that market's vocabulary and idiom | local / self-hosted |
| **Engineering org** | review notes, runbooks, specs, past PRs | a reviewer or planner tuned to house conventions, wired into factory stations | factory runtime |

The best first project is usually the smallest, most valuable job: a triage or
extraction task with clear answers, where a small tuned model replaces an API
call or a manual step. Start there, prove it on the scorecard, then grow into
voice, knowledge and larger tasks.

---

## Prompts, retrieval, or weights?

- **A prompt tweak or few-shot examples** are the cheapest fix and come first
  ([Evaluating your agent](evaluating-agents.md), [Judges](judges.md)).
- **Retrieval** is the right tool when the only need is looking facts up in a
  source that changes.
- **Fine-tuning** is for behaviour and domain fit: output format, labels and
  structure prompts keep missing; voice and house style; terminology and
  reasoning patterns; absorbing reference material into a model you want to
  own; shrinking cost and latency with a small model; running where no API is
  reachable.

Evals are how you *prove* a tuned model is better — they are not the only
reason to train one. It is not a fix for a broken eval or a substitute for
giving the model the context it needs.

---

## Quickstart

Four calls — plan, train, score, package (then deploy) — and a complete runnable example lives
in [`examples/finetune/triage.py`](../examples/finetune/triage.py).

```python
from circuitflow_finetune import fine_tune

job = fine_tune(
    name="support-triage",
    base="auto",                  # picks an open model that fits the target
    data="evals/support.csv",     # evals, support threads, or a domain corpus
    recipe="sft",                 # sft · domain · dpo
    eval="evals/support.csv",     # the scorecard; split held out automatically
    target="auto",                # local machine, Circuit Clusters, or your own servers
)

job.plan()      # data check, model shortlist, time and cost — before anything trains
job.run()       # trains where the compute is
job.evaluate()  # base vs tuned on held-out cases: the scorecard
job.package()   # serve, or export to GGUF / WASM; registers support-triage@1
job.promote("prod", by="alice", note="passes held-out gate")
```

Then use it like any other model binding — by alias or exact version:

```python
from circuitflow import agent

@agent(model="support-triage@prod")   # or @1 to pin the exact version
def route_customer_question(question: str) -> str:
    """Route the customer question to exactly one label."""
```

Nothing about `@agent`, `@harness`, factory stations or `evals` changes — a
tuned model is registered in `CONFIG["models"]` like any other provider (see
[Models](models.md)). The stages are also available from the CLI (below), so
each step can run on its own, in CI, or with no terminal attached.

### Dependencies install themselves

You do not have to pre-install a training stack or server runtime. When a
backend or runtime is missing, the library detects it, says what it is
installing, and installs into the current Python environment with `pip` (or
`uv` when available): `mlx-lm` on Apple Silicon, `torch`+`transformers`+`peft`
elsewhere, `llama-cpp-python[server]` for the llama.cpp server, and optional
PDF/DOCX readers on first use. Disable this with
`CIRCUITFLOW_FINETUNE_NO_INSTALL=1`, or pre-install explicitly:

```bash
circuitflow finetune install                 # detect this machine and install what it needs
circuitflow finetune install --what mlx      # or hf | llamacpp | vllm | ollama
```

### Plan before anything trains

`job.plan()` prints what will happen and refuses nothing you asked for:

- a read of the data: record kinds, row counts, tokens, split sizes, sample
  rows, and flags worth knowing (duplicates, train/holdout overlap, optional
  redaction results);
- 2–3 base-model candidates from the catalog that fit the target, with
  licence, size, VRAM/quantisation and context length;
- estimated training time and cost per target (rough; the measured duration is
  recorded in `outputs/report.json` as `duration_seconds` and shown when the run
  finishes);
- a target check: if a recipe and accelerator don't support each other, it
  says so here, not mid-run.

---

## The scorecard gate

Training is never proof by itself. `job.evaluate()` holds out a fold of the
eval cases before training and reports two things separately:

- **fit** — how the tuned model does on cases it trained on;
- **held-out** — how it does on cases it never saw.

Promotion is your call, not a block: the report shows base vs tuned, per-tag
breakdowns ([Report](evals.md#reports-metrics-and-exports)), and a few
side-by-side outputs. A scorecard that only looks at trained-on cases is not
evidence; the held-out number is the one to quote. Small suites say so
(`n=12`, confidence) and point at `generate` and more logged runs to grow the
set.

When you export a quantised artifact (q4/q5 GGUF, WASM bundle), `evaluate()`
can re-run the gate on that artifact — if quantisation costs accuracy, the
card shows it before it reaches production.

For fuzzy or rubric answers, pass a judge instead of exact match — any
callable `judge(actual, expected)` returning a bool, a `{"passed": ...}` /
`{"score": ...}` mapping, or an `evalkit` verdict. With `evalkit` judges
([Judges](judges.md)):

```python
from circuitflow.evalkit import similarity_judge

card = job.evaluate(
    tuned_predictor=...,
    base_predictor=...,
    judge=similarity_judge(0.8),     # or llm_judge(rubric="...", model="...")
)
```

`evaluate()` with no predictors starts the tuned and base models as local
servers, scores them, and stops them; `max_tokens=` keeps long reasoning base
models from slowing the run.

---

## Recipes

| Recipe | Trains on | Teaches |
|---|---|---|
| `sft` | `completion`, `conversation`, `trace` records | behaviour: format, labels, tone, task accuracy |
| `domain` | `text` records (optionally + `completion`) | a corpus: domain-adaptive pretraining, then optional instruction stage |
| `dpo` | `preference` records | choose the better answer: from pairwise judges, gate decisions, failed-vs-fixed retries |

Classification is a `completion` recipe with normalised labels — not a
separate kind. See [Training data](training-data.md) for the record kinds and
which sources produce them.

---

## Data

Any of these can be the input — the source picks a builder, or you name one
explicitly when a file extension isn't enough ([Training data](training-data.md)):

- **Evals** — labeled cases in [Evals](evals.md) format (`input` + `expected`,
  judges with rubrics) become training rows directly; judged-only cases become
  rejection-sampled `completion` rows or `preference` pairs.
- **Support conversations** — ticket/chat exports become thread pairs; approved
  replies are mined as targets, escalated or rejected threads become preference
  pairs.
- **A domain corpus** — PDF/DOCX/MD/books become document-chunked `text`
  records for `recipe="domain"`; the corpus can also be turned into grounded
  instruction rows when you want a model that answers in your terms.
- **Recorded runs** — `cases_from_events` and run records turn production
  traces into `trace`/`completion` records, including failures.

Everything is normalised into records and rendered for the chosen base model
by the renderer, which applies the model's own chat/tool template and the
training mask. Trainers never guess what should be predicted. Full details,
splits and the data card: [Training data](training-data.md).

---

## Compute targets

One portable job bundle (`job.json` + data + eval + outputs) runs on any of
these. The runner is the only platform-specific part; the recipe is the same.

| Target | What it is | How training runs |
|---|---|---|
| `local` | this machine | Apple MLX (native), NVIDIA CUDA or AMD ROCm, CPU fallback |
| `circuit` | a Circuit Cluster | submit to the pool; the cluster picks the GPU node and streams progress back |
| `ssh` | any self-hosted GPU server | Docker/container run over SSH with dataset/artifact sync |
| `kubernetes` | your cluster | job with GPU node selection, volumes/PVC or bucket I/O, image pinned by digest |
| `slurm` | enterprise HPC | `sbatch`, poll, fetch artifacts |
| plugin | anything else | implement the `Runner` interface and wire in your scheduler |

- **Heavy dependencies are installed per target when needed.** They live in
  the pinned trainer image for cluster/k8s/Slurm targets, arrive as the
  `[finetune-mlx]` / `[finetune-cuda]` extras on the machine that trains, or
  are auto-installed on first use by the local backend and server runtime.
- **SSH targets bootstrap themselves.** `ssh://user@host` creates a venv on the
  remote machine, installs this package, and auto-installs the right trainer
  (MLX on macOS, CUDA torch + transformers + peft on NVIDIA), then uploads the
  bundle, streams progress, trains, and fetches the adapter back. Point it at
  a passwordless SSH alias (`target="ssh://gpu-box"`) or pass an
  `SshRunner(host=..., python=...)` when you want an existing environment.
- **Air-gapped and enterprise-friendly.** Base weights can come from a local
  path or private mirror, the dataset comes from the bundle, images are pinned
  by digest, and outputs land in the store you choose.
- **Lineage is recorded.** `report.json`, the model card and the state-ledger
  version carry the base model, dataset hash, recipe, target and eval scores,
  so any tuned model can be traced back to what made it. Add custom fields in
  `lineage`/hooks when your platform records more (image digest, git SHA).

Single-node multi-GPU is supported through the image's `torchrun`; multi-node
is a cluster-image option that follows.

---

## Package locally, then deploy

Two distinct steps, matching CircuitFlow's own `deploy`:

- **`job.package(target=..., out=...)`** writes model files, run scripts and
  `models/registry.json` under `out/` on this machine and registers an
  immutable version (content hash, manifest, binding, scorecard, lineage) in
  `.circuitflow/state.db`. It does **not** upload, provision or start a server.
  Targets: `transformers`, `merged`, `vllm`, `llamacpp`, `ollama`, `wasm`,
  `in-process`. Promote/rollback with `job.promote("prod")` /
  `job.rollback("prod")` or `circuitflow models ...` ([MLOps coverage](mlops.md)).
- **`job.deploy(destination, ...)`** actually sends or runs the result:
  - `job.deploy("huggingface", repo="acme/triage", kind="adapter"|"merged"|"gguf", private=True)`
    uploads to the Hugging Face Hub with a generated model card (needs `HF_TOKEN`).
  - `job.deploy("local", runtime="transformers", port=8080)` starts a local
    OpenAI-compatible server and returns it (same as `job.serve(...)` + `.start()`).
  - SSH serving and cloud providers (AWS/GCP/Azure/Kubernetes) are **not automated
    yet** — package locally, copy/upload the folder, and run it with that host's
    runtime (see the [tutorial](hf-to-browser-guide.md#5-package-locally-then-deploy)).

The trained model is a portable artifact, not a hosted endpoint. From the same
bundle:

- register it as a normal model binding — `@agent(model="support-triage")`;
- serve from **Ollama**, **llama.cpp server**, or **vLLM/TGI**;
- `package(target="merged")` merges the adapter into standalone HF weights —
  no PEFT at runtime, served directly by the `transformers` runtime or any
  HF-compatible server;
- export **GGUF** (q4–q8) for a single binary that runs on any x86/ARM server,
  laptop, or small box (conversion uses llama.cpp's converter + quantizer);
- export a **WASM/WebGPU bundle** that runs in the browser, reusing Circuitry's
  WASM runtime — or an in-process provider with no separate server at all.

See [Portable models](portable-models.md) for what each target supports and
what the capability metadata records (context, tool calling, device classes).

---

## Run it locally: start, stop, swap

The same package manages local OpenAI-compatible model servers, so training
and running live together and the runtime is a choice, not a commitment:

```python
from circuitflow_finetune import serve, http_predictor

# no manual server juggling for the gate: starts tuned + base, scores, stops both
card = job.evaluate()

# or serve the tuned model for a workflow
with job.serve(runtime="mlx") as server:
    print(server.base_url)     # http://127.0.0.1:PORT/v1
    print(server.config())     # CONFIG["models"] entry for @agent
    predictor = http_predictor(server.base_url, server.model)

# swap runtimes on the same port — the binding URL never changes
for runtime in ("mlx", "llamacpp", "vllm", "ollama"):
    with serve("Qwen/Qwen3-0.6B", runtime=runtime, port=8080) as server:
        ...  # same base_url: http://127.0.0.1:8080/v1
```

- **Runtimes:** `mlx` (mlx-lm server), `transformers` (built-in HF + PEFT
  server — works on Windows too), `llamacpp` (`llama-server`, GGUF + LoRA
  adapter; falls back to `llama-cpp-python[server]`), `vllm` (LoRA modules),
  `ollama` (`ollama create`, unloads on stop), and `custom` with your own
  `command=[...]` (placeholders `{model}`, `{adapter}`, `{host}`, `{port}`).
- **Managed lifecycle:** free port allocation, readiness polling, early-exit
  errors with the server log, `start()` / `stop()` / context manager, and a
  `binding()` / `config()` entry that CircuitFlow's `@agent` and `models`
  layer can use directly.
- **Call it from a workflow.** `server.config("support-routing")` is a normal
  CircuitFlow `models` entry:

  ```python
  from circuitflow import models

  with job.serve(runtime="auto") as server:
      model = models.make("support-routing", config=server.config("support-routing"))
      print(model.complete([{"role": "user", "content": "I was charged twice."}]).text)
  ```

  Or put the binding in `CONFIG["models"]` and use
  `@agent(model="support-routing")` / a factory station as usual.
- **Headless CLI:**
  `circuitflow finetune serve BUNDLE --runtime mlx [--base] [--port 8080]`
  prints the base URL and CONFIG entry, serves in the foreground, and stops
  cleanly on Ctrl-C.

---

## Quant variants: measure before you choose

Deploy formats are variants of the same tuned model, each with its own held-out
scorecard. Export the ones that fit your targets, score each, then let
`quant="auto"` pick the smallest variant whose accuracy stays within tolerance
of the best measured one:

```python
job.export_quants(["gguf:q4_k_m", "gguf:q8_0", "mlx:4bit"])
job.evaluate_variants()            # each variant is served, scored on holdout, stopped
print(job.variant_table())         # variant · size · devices · held-out (delta)

job.package(target="ollama", quant="auto")     # copies the selected GGUF + Modelfile
job.package(target="llamacpp", quant="q8_0")   # or pick one explicitly
```

```bash
circuitflow finetune export BUNDLE --quant gguf:q4_k_m,gguf:q8_0,mlx:4bit --evaluate
circuitflow finetune package BUNDLE --target ollama --quant auto
```

- **GGUF** (`q4_k_m`, `q5_k_m`, `q8_0`, …): converts the merged weights with
  llama.cpp and quantizes with `llama-quantize`. Tools are resolved from
  `LLAMA_CPP_DIR`/PATH/`--llama-dir`; if missing, the converter source,
  `gguf` and `sentencepiece` are fetched/installed automatically.
- **MLX** (`4bit`/`6bit`/`8bit`, Apple Silicon): `mlx_lm.convert -q`.
- **Selection:** `auto` uses the smallest measured variant within `tolerance`
  (default 0.02) of the best held-out score on compatible devices/runtime. No
  measurements → it says “NOT evaluated” rather than pretending; if nothing
  fits memory/device it fails with the sizes.
- **Measured:** Qwen3-4B support routing — merged bf16 held-out 1.00; GGUF
  `q4_k_m` (2.33 GB) served by `llama-server` held-out 1.00; MLX 4-bit export +
  eval path exercised on Qwen3-0.6B.
- **Training vs quantising:** train with bf16 LoRA or QLoRA (4-bit base only
  to save VRAM), merge into bf16 (`merge_adapter`), then export/measure quants.
  Training directly on a prequantised base and serving base+adapter is an
  option for adapter/shared-base setups, not the default.

---

## CLI

The Python API is the source of truth; the CLI is a thin, headless-friendly
wrapper with stage-by-stage commands:

```bash
circuitflow finetune doctor          # what this machine/target can run
circuitflow finetune install         # detect and install what this machine needs
circuitflow finetune targets         # reachable training targets
circuitflow finetune init            # hardware check + base-model shortlist
circuitflow finetune data add ./faq.csv
circuitflow finetune plan            # data card, model shortlist, time and cost
circuitflow finetune run --recipe sft
circuitflow finetune status <job>    # reattach to a running or finished job
circuitflow finetune export          # quant variants (GGUF / MLX) + score each
circuitflow finetune eval            # scorecard + promotion report
circuitflow finetune serve           # run the tuned model locally (mlx | llamacpp | vllm | ollama)
circuitflow finetune package --target ollama
```

- **Progress:** one live block on a terminal (queue/setup/train/eval/export,
  epoch, step, loss, elapsed time and ETA); plain lines when piped; `--json`
  emits NDJSON events for scripts and CI. The finished report carries the
  measured training duration (`duration_seconds`, plus loop-only
  `train_seconds`).
- **Headless:** `--yes` applies the printed plan with no prompts; every bit of
  state lives in the run bundle; distinct exit codes separate data errors,
  training failures and a gate that didn't pass.
- **Interruptible:** `Ctrl-C` leaves the last checkpoint resumable; remote
  jobs keep running and `status` reattaches.
- **Remote-safe:** nothing requires a TTY, a browser, or a GPU on the machine
  you launch from.

---

## Extend and integrate

The first cut ships records, the loss-masked renderer, builders for evals /
conversations / corpus / prompt-response files, `sft` and `domain` recipes,
local/MLX/CUDA training, the job bundle, `circuit`/`ssh`/`kubernetes`/`slurm`
runners, the eval gate and scorecard, deployment to Ollama / llama.cpp / vLLM /
GGUF / WASM bundles, and automatic version registration/promotion.

Every seam is small and open:

- **Training runners** — implement `Runner` and `register_runner("mine", factory)`
  for a GPU marketplace, scheduler or internal cluster; `ssh://`, `kubernetes`,
  `slurm` and `circuit` are built in.
- **Serving runtimes** — `custom` takes your own command (`{model}`,
  `{adapter}`, `{host}`, `{port}` placeholders); `ModelServer.binding()` /
  `.config()` feeds the built-in OpenAI-compatible model layer.
- **Evaluation** — pass any `judge(actual, expected)` callable to `job.evaluate`;
  combine with `evalkit` judges, rubrics or your own platform.
- **Yet to be wired in-tree** — `dpo` records/builders exist but the trainer
  backend is not wired (use `sft`/`domain`); UI/wizard in Circuitry Studio,
  hosted training, RL/GRPO, multi-node training and third-party GPU-marketplace
  runners are extension points, not gates.

Tested end to end: eval-driven SFT on Apple Silicon (MLX, Qwen3-0.6B) and
NVIDIA CUDA (HF, Qwen3-4B: held-out 0.00 → 1.00), local model servers and
runtime swapping, auto-install/bootstrap, and remote SSH training with a
freshly bootstrapped remote environment.

---

## See also

- [The improvement loop](improvement-loop.md) — iterate with evals, prove improvement/regression automatically, fine-tune, promote and roll back
- [Hugging Face to browser chat](hf-to-browser-guide.md) — reference model download → fine-tune → GGUF quant → browser chat
- [Training data](training-data.md) — records, builders, masking, splits, data card
- [Portable models](portable-models.md) — what runs where, and the capability metadata
- [Evals](evals.md) · [Evaluating your agent](evaluating-agents.md) · [Judges](judges.md)
- [Models](models.md) — bindings, providers, local servers
- [In production](enterprise.md) — deploy targets and enterprise posture
