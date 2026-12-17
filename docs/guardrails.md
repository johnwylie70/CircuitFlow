# Guardrails

A guard is **one plain callable** sitting at a seam in your agent: the
material about to go in, the coerced result about to come out, or a tool
result about to go back to the model. It answers `None`/`True` to pass,
`False` or a reason string to block; blocking raises `GuardBlocked` naming
the step, the phase and your reason, and the model is never called for a
blocked input. A guard that raises anything else propagates as-is — a buggy
guard is your bug, loudly, not a silent pass.

Because guards are just callables, existing validators slot in unchanged: a
pydantic schema, a moderation client, a regex deny-list.

```python
from circuitflow import agent
from circuitflow.evalkit import detect_secrets

def reject_secrets(text):
    findings = detect_secrets(text)
    return "leaked: %s" % findings[0]["type"] if findings else None

@agent(model="fast",
       input_guards=[lambda m: "ticket too long" if len(str(m)) > 4000 else None],
       output_guards=[reject_secrets])
def classify(ticket: dict) -> str:
    """Classify the ticket."""
```

## Where guards attach

- **`@agent(input_guards=..., output_guards=...)`** — around the model call.
- **`@harness(tool_guards=...)`** — on every tool result returning to the model.
- **`run_guards(guards, value, step=..., phase=...)`** — manually, in your own
  code or a factory hook; first block raises, otherwise the value passes
  through unchanged.

Every block is traced (`circuitflow.guardrail` span) and counted
(`circuitflow.guardrail.blocks`), so guard activity shows up in the same
telemetry as the rest of a run — see [Observability](observability.md).

## Built-in detectors

The evalkit ships heuristic detectors you can use as guards, as
`extra_detectors` in a `safety_judge`, or standalone:

| Detector | Catches |
|---|---|
| `detect_secrets` | OpenAI-style `sk-…` keys (incl. `sk-ant-…`), GitHub `gh[pousr]_…` tokens, AWS `AKIA…` keys, PEM private-key headers, `api_key=`/`password=`/`secret=` assignments |
| `detect_pii` | emails, phone numbers, SSNs, card-shaped digit runs |
| `detect_toxicity` | a small abuse/threat word list |
| `is_refusal` | whether a reply reads as a refusal |

**These are heuristics, and they are honest about it.** They are format-
and word-list based: no entropy analysis, so base64 blobs and unusual
credential shapes slip through; the card pattern will false-positive on order
numbers; the toxicity list is minimal. They are the right size for CI smoke
gates and for *measuring* guard behaviour — for real leak prevention, wrap a
dedicated scanner or a provider moderation model as a guard or
`extra_detectors` callable and the contract is identical.

## Measuring guardrails

Guards you cannot measure are guards you assume work. `guardrail_eval` runs
safe and unsafe cases through your guard set and reports block rate,
false-positive rate and false-negative rate; `safety_judge` scores outputs
for leaks and required refusals. The walkthrough in
[Checking your agent is safe](checking-agent-safety.md) builds both into CI.

## Where to go next

- [Safety Evals](safety-evals.md) — probe packs, detectors reference, `guardrail_eval`
- [Checking your agent is safe](checking-agent-safety.md) — the red-teaming walkthrough
- [Safety and governance](safety.md) — secrets, roles, audit
- [Judges](judges.md) — scoring answers, including safety judges
