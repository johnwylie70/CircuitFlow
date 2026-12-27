# Training data

Fine-tuning input is **typed records**, not one chat-Q&A file. Q&A is the
simplest case, but a book, a support thread, an agent trace and a judged eval
case each need a different thing to be predicted — and that is the information
the training run depends on.

Two pieces are kept apart:

- **records** — what the data is: roles, content, and which parts are the
  model's job to predict;
- **rendering** — how a record becomes tokens for a specific base model: its
  chat template, tool-call format, special tokens, and the loss mask.

Records never contain model control tokens. That one rule is what lets the
same dataset train Qwen, Llama, Mistral or any other open model without
duplicating data per family.

---

## Record kinds

Every record has a small envelope:

```jsonc
{
  "id": "…",                     // stable id
  "kind": "completion",          // one of the five below
  "split": "train",              // train | val | holdout
  "source": {                    // provenance, shown in the data card
    "builder": "evals",
    "path": "evals/support.csv",
    "row": 42
  }
}
```

Only add a kind when the **loss geometry** differs — not for each task type.

### `completion` — context in, target out

Loss is on `target` only; `context` is masked. Covers Q&A, extraction,
classification (normalised label rendered as the target), synthetic knowledge
Q/A, and anything with a reference answer.

```jsonc
{
  "kind": "completion",
  "context": [
    {"role": "system", "content": "You triage support tickets."},
    {"role": "user", "content": "Where is my order #4821?"}
  ],
  "target": "track_order"
}
```

### `conversation` — a multi-turn thread

Roles are the domain's roles. `train_on` names whose turns are the model's job;
everything else is context.

```jsonc
{
  "kind": "conversation",
  "turns": [
    {"role": "customer", "content": "My invoice shows the wrong plan."},
    {"role": "agent", "content": "Happy to fix that — could you share the invoice id?"},
    {"role": "customer", "content": "INV-2041."},
    {"role": "agent", "content": "Thanks. I've moved you to the Starter plan and refunded the difference."}
  ],
  "train_on": ["agent"]
}
```

### `text` — a corpus document

Loss on everything, with `doc_id` kept so chunks never bleed across documents
(packing respects boundaries) and so eval contamination can be checked.

```jsonc
{
  "kind": "text",
  "doc_id": "im-ch24",
  "text": "Chapter 24 …"
}
```

### `trace` — an agent or tool trajectory

Trains on the model's decisions and tool calls. Tool results are environment
output and stay masked. Tool schemas travel with the record so the renderer can
format calls the way the *target* model expects.

```jsonc
{
  "kind": "trace",
  "tools": [{"name": "lookup_order", "parameters": {"type": "object", "properties": {"id": {"type": "string"}}}}],
  "messages": [
    {"role": "user", "content": "Where is order 4821?"},
    {"role": "assistant", "tool_call": {"name": "lookup_order", "arguments": {"id": "4821"}}},
    {"role": "tool", "name": "lookup_order", "content": "{\"status\": \"shipped\", \"eta\": \"Tue\"}"},
    {"role": "assistant", "content": "Order 4821 shipped and arrives Tuesday."}
  ],
  "train_on": ["assistant"]
}
```

### `preference` — choose the better answer

For `recipe="dpo"`. Comes from pairwise judges, gate decisions
(approved vs rejected), and failed-vs-fixed retries.

```jsonc
{
  "kind": "preference",
  "context": [{"role": "user", "content": "My invoice shows the wrong plan."}],
  "chosen": "Happy to fix that — could you share the invoice id?",
  "rejected": "Contact billing.",
  "reason": "pairwise judge: chosen is actionable and specific"
}
```

---

## Where records come from

Builders turn the things you already have into records. Every builder emits
the same kinds, so recipes don't care which source produced a row.

| Source | Builder | Emits |
|---|---|---|
| **Evals** — cases with `input` + `expected`, [judged cases](evals.md) | `evals` | `completion` (reference target), `preference` (pairwise winners); judged-only cases via rejection sampling |
| **Support / chat exports** — CSV, JSONL, transcripts | `conversations` | `conversation` (approved replies as target turns), `preference` (escalated/rejected vs good) |
| **Domain corpus** — PDF, DOCX, MD, text | `corpus` | `text` (document-chunked; optional instruction stage via grounded pairs) |
| **Prompt → response files** | `files` | `completion` (pick columns, system prompt, chat template) |
| **Recorded runs and traces** | `traces` | `trace` from agent events; `completion`/`conversation` from recorded pairs; `cases_from_events` feeds `evals` |

### How judges become training data

- **Reference answer** (`expected` + deterministic judge) → `completion` with
  `target = expected`.
- **Rubric / LLM judge, no reference** → *rejection sampling*: sample the base
  model (or a teacher) N times, keep outputs the judge passes, and emit them as
  `completion` rows. Pairwise judge winners become `preference` pairs.
- **Evals stay eval-shaped at rest.** They are projected into training records
  only when you choose to train on them, so the evaluation identity stays
  separable from the training set.

### Writing your own source

A builder is just a function returning records (or writing the same JSONL).
Nothing downstream cares where they came from; provenance goes in `source`.

---

## Rendering and loss masking

The renderer is the only code that knows model families. It:

1. takes a record and applies the chosen base model's own chat template,
   tool-call format, thinking-token convention and special tokens;
2. tokenises and **builds the mask itself**, emitting `input_ids` and `labels`
   (trainable tokens vs masked) — the trainer consumes pre-masked samples and
   does not guess. `assistant_only_loss`-style heuristics stop at chat roles;
   they know nothing about `customer`/`agent` turns or masked `tool` results;
3. makes `text` sequences pack to the context length while respecting
   `doc_id` boundaries.

A trace captured from one model is re-rendered for the student — the format is
the student's, never the source model's. Recipes then stay a thin config over
the trainer backends (TRL/PEFT on CUDA/ROCm, MLX-LM on Apple Silicon), while the
loss geometry is the same everywhere.

---

## Splits and contamination

- Split before training, never randomly: by document/thread/task, so the same
  thread or chapter can't appear in both train and holdout.
- **Held-out eval cases** are what the scorecard reports on
  ([Fine-tuning a model](fine-tuning.md#the-scorecard-gate)). Fit scores and
  held-out scores are always separate.
- **Contamination check:** an eval case that also appears in training data is
  reported in the data card, not silently dropped.
- Small suites are reported honestly (n, confidence) with pointers to
  `generate` and more logged runs.

---

## The data card

Every dataset build prints a data card, stored in the bundle next to
`job.json`:

```text
support-triage · 1,284 records · 2.1M target tokens
  kinds:      completion 612  conversation 488  preference 184
  splits:     train 1,040  val 122  holdout 122  (by thread)
  sources:    evals/support.csv (300) · tickets/2026-*.csv (984)
  checks:     duplicates removed 41 · contamination 0 · overlap 0
  flags:      pii redaction on (common markers) · 2 rows flagged long (dropped)
  samples:    one preview per kind
```

Flags are information, not gates: redaction is opt-in, licence notes and
coverage checks are recorded for the company to judge — what they bring is
their call, and the card makes it visible.

---

## Example: evals to records

```python
from circuitflow_finetune import build_records

records = build_records(
    "evals/support.csv",        # the same dataset circuitflow eval reads
    kind="evals",
    holdout=0.2,                # reserved before training
)
# records -> list of dicts; record.write_jsonl("sft.jsonl")
```

A support export and a corpus work the same way:

```python
conversations = build_records("tickets/export.csv", kind="conversations")
corpus        = build_records("manuals/", kind="corpus")
```

Then point `fine_tune(data=...)` at the source or the prepared records — see
[Fine-tuning a model](fine-tuning.md).

---

## See also

- [Fine-tuning a model](fine-tuning.md) — recipes, targets, scorecard, deploy
- [Portable models](portable-models.md) — what the artifact runs on
- [Evals](evals.md) — cases, judges, reports, `cases_from_events`
- [Judges](judges.md) — what "correct" means
