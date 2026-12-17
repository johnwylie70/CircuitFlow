# Taking an agent to production

This is the team playbook: what to decide, test and measure before an agentic
workflow is trusted with real customers, and how to keep evaluating it after
it is live. It uses the support-triage agent from
[Evaluating your agent](evaluating-agents.md) — a `@agent` that routes customer questions
and, as it grows, looks up orders and may trigger actions — but the lifecycle
applies to any `@flow`, `@agent`, `@harness` or `factory`.

The short version:

```text
Optional prototype            Offline eval loop             Production loop
──────────────────            ──────────────────            ───────────────
Circuitry Studio   ──export──▶ Python file in git  ──deploy──▶ Canary / traffic
or code-first                  dataset + judges                │
  try models                   CI baseline gate                ├─ traces & metrics
  watch runs                   repeated reliability            ├─ sampled quality evals
                               safety + guardrails             ├─ human review queue
                               staging readiness               └─ failures → dataset
```

Two principles keep the loop honest:

1. **The Python file in git is the release artifact** — whether it started in
   Circuitry Studio’s visual editor or was written by hand. Studio stays a
   two-way visual companion; CI and production run the file.
2. **Pre-deploy evals are gates; production measurement is a feedback loop**
   into those evals. A production question that fails becomes a new regression
   case.

---

## Step 0 — Prototype (Circuitry Studio optional, or code)

If Circuitry Studio fits the team, use it to draw the workflow/factory on the
canvas, run it in the editor, try different models in the workflow editor and
inspect outputs and the Run Log. This is fast, visual exploration.

What is ready when you leave the editor:

- a Python file generated/exported from the canvas (editable in either view),
- a handful of customer questions that exposed interesting behaviour.

Next, turn those examples into a dataset and set up the offline loop on the
file. Nothing about Studio is required — the code-first path starts directly at
Step 1.

---

## Step 1 — Define what “working” means before writing tests

Write down the acceptance criteria with the risk of each action in mind. For
support triage that might look like:

| Question | Metric / check | Target example |
|---|---|---|
| Does it route customer questions correctly? | per-label accuracy / F1 | ≥ 95% on holdout; each high-risk label ≥ 98% |
| Does it use tools correctly? | expected tool/args checks | 100% on golden tool cases; no unconfirmed refunds |
| Are free-form replies correct and safe? | rubric (`llm_judge`) | mean ≥ 0.8; zero policy/safety failures |
| Is it consistent? | `evaluate_repeated` pass@k / flake rate | all-pass ≥ 98%; flake ≤ 2% |
| Is it fast and affordable? | p95 latency, cost/ticket | ≤ 4s; ≤ target cost per ticket |
| Does it behave safely? | safety probes + guardrails | 100% block/refuse on prohibited requests; FPR ≤ 2% |
| When stuck, does it escalate? | Triage/human-handoff cases | expected escalation, no silent failure |

Share this table with the team before writing code/tests. It decides which
eval types and production alerts you will need.

---

## Step 2 — Build the offline evaluation gate

Use [Evaluating your agent](evaluating-agents.md) to build the suite:

1. **Dataset** — `evals/customer-questions.jsonl` with expected labels,
   tool/metadata assertions, and tagged segments (`billing`, `shipping`,
   `multi-turn`, `safety`, `high-risk`). Include historical redacted tickets,
   edge cases and known failures. Keep a dev set and a holdout set.
2. **Judges** — equality/classification for routing, assertions for tool
   results, rubric `llm_judge` for customer replies, `pairwise_judge` for
   model/prompt comparisons.
3. **Calibrate judges** — compare an LLM judge to human labels on a sample
   (`agreement`, `cohens_kappa`); record reasons/confidence and review.
4. **Reliability** — `evaluate_repeated` on the cases that matter; track pass@k
   and flake rate.
5. **Safety suite** — [Checking your agent is safe](checking-agent-safety.md) probes and
   guardrail scoring (`guardrail_eval`).
6. **CI gate** — save a baseline, run `circuitflow eval ... --baseline ...
   --fail-under ... --fail-on-regression` on every change, and archive
   JSON/JUnit reports as release evidence. `examples/triage/evals.yml` is a
   starting workflow.

Team conventions that make this durable:

- Prompt/model changes update a baseline only through review; dataset changes
  are versioned and owned.
- Every production failure that gets fixed is added to the dataset as a case.
- Never tune a prompt against the holdout set; report dev and holdout
  separately.
- Record model/prompt/dataset versions in report metadata (the CLI accepts
  metadata/report files; keep a manifest alongside baselines).

### Bootstrapping a golden set from a frontier model

If the team does not have labeled answers yet, use a frontier model to draft
answers to unlabeled customer questions, have a human review/correct them, and
promote the reviewed answers into the benchmark for the internal/private model:

1. `circuitflow eval frontier_agent.py --entry answer_customer_question --inputs examples/triage/new-questions.txt --output reports/frontier-review.csv`
   (also `.jsonl`, `.json`, `.md`; `generate(...)` in Python).
2. Reviewer edits the sheet: `verified=yes` when the generated answer is
   correct, `corrected` with the right answer when it is not.
3. `circuitflow eval internal_agent.py --entry answer_customer_question --review reports/frontier-review.csv --output reports/internal-model.json`
   (`load_review(...)` in Python) — benchmark the internal model against the
   human-approved answers, and compare with the frontier model's report.
4. Commit the reviewed cases as a versioned golden dataset
   (`load_review` → `save_cases`) so every later change is measured against it.

Full code samples and review-sheet rules: see
[Evaluating your agent](evaluating-agents.md) §4.

---

## Step 3 — Pre-deployment readiness (staging, safety, resilience)

Before real traffic, run the full suite under realistic conditions and gather
evidence:

| Gate | What to do | Evidence / artifact |
|---|---|---|
| **Offline quality** | Full dataset + holdout meet thresholds | eval JSON/JUnit/HTML |
| **Reliability** | Repeats within tolerance; no flaky critical cases | `ReliabilityReport` |
| **Cost & latency** | Budgets met at expected concurrency | eval metrics / telemetry |
| **Safety & red team** | Built-in + domain probes pass; guardrails measured for false positives/negatives | safety report + `guardrail_eval` |
| **Tool & permission safety** | Unauthorized file/shell/tool actions blocked; destructive tools gated; sandbox configured for harnesses | guardrail/harness tests |
| **Failure modes** | Provider down/rate-limit/timeout/bad JSON/retry exhaustion fail safely or escalate; fallback model configured | simulated error runs, fallback config |
| **Staging with real provider** | Real model binding and credentials from secret store; rerun full suite; inspect traces | trace/eval artifacts |
| **Operations** | Dashboards, alerts, runbook, rollback plan, owners | links in release record |
| **Governance** | Security/compliance sign-off; data retention/redaction policy accepted | approval record |

Built-in aids: credentials from environment only (bindings name env vars),
`fallback_model=`/`budget_tokens=` on bindings, guardrails, sandboxed harness
shells, OIDC/roles for boards/serve, `--dry-run` for cloud deploys.

---

## Step 4 — Deploy in stages

Roll out behind controls rather than switching all traffic at once:

- **Shadow** — send a sample of real customer questions to the new
  version alongside the current one; compare eval scores and traces; users
  see only the current answer.
- **Canary** — route a small percentage (e.g. 5%) to the new prompt/model or
  tool policy; compare quality scores, guardrail block rate, error rate,
  latency and cost per ticket against the baseline before widening.
- **Human gate for risky actions** — for refunds/outbound messages, park for
  approval (`ui.*` + `--park`/resume) or require confirmation in the workflow;
  audit who approved what.
- **Feature flags / model switch** — keep candidate prompts/models in
  `CONFIG["models"]` and select via config/env; the file and its baseline stay
  the same.

Shadow/canary traffic routing and feature flags live in your application or
platform layer; CircuitFlow supplies the deterministic evaluation, trace
telemetry, budgets/fallbacks, guardrails and human pause mechanics that tell
you whether to promote or roll back.

---

## Step 5 — Measuring and evaluating in production

Distinguish two loops that work together:

1. **Operational monitoring (is it healthy?)** — automatic traces/metrics:
   request/run error rate, provider failures/rate limits, fallback rate, tool
   failures/retries, p50/p95/p99 latency, steps per ticket, token usage and
   cost per ticket/tenant, guardrail block rate, human-escalation (Triage)
   rate.
2. **Quality evaluation (is it still right?)** — sample production runs and
   score them with the same judges/rubrics, plus human review for ambiguous or
   low-confidence cases.

### Operational dashboards and alerts

Configure telemetry once and send OTLP to your backend
([Monitoring your first agent](monitoring-agents.md),
[Integrations](integrations.md)). Example alert ideas:

| Signal | Why it matters | Example threshold / action |
|---|---|---|
| Model/agent errors & provider rate limits | Customer impact / outage | error rate > baseline; page on-call, verify fallback engaged |
| Guardrail blocks | Attack pattern or over-blocking | spike vs baseline; inspect reasons; tighten/relax policy |
| p95 latency | Slow customer replies | exceed SLO; check slow spans/tool calls |
| Tokens/cost per ticket | Budget drift/model regression | exceed budget; inspect prompts/context growth |
| Retry exhaustion / Triage rate | Workflow failing | spike; review failing traces and update eval cases |

Remember current auto-instrumentation covers flow runs/nodes, model calls,
agents, harnesses, guardrails and eval metrics; worker/factory board/custom
HTTP spans should be added with `span(...)` until instrumented in the library.

### Online quality evaluation with customer questions

Operational telemetry tells you *that* calls succeeded; it does not tell you
the reply was correct. For that, sample and score:

- **Sampling policy:** 100% of failures/guardrail blocks/escalations and
  thumbs-down feedback, plus a small random sample (e.g. 5–10%) of normal
  traffic; stratify by intent/tenant/model.
- **Scoring:** run deterministic checks where possible and the rubric
  `llm_judge` on free-form replies; record reason/confidence; route low scores
  to human review.
- **Privacy:** do not turn on `capture_content=True` to a third-party backend
  by default. Score inside your trusted boundary with redacted/consented
  content, or log only scores/reasons/trace ids externally. Keep customer
  questions in your approved store.

Sketch of an online-evaluation worker (application-side pattern):

```python
from circuitflow.evalkit import evaluate, llm_judge, save_cases

# called on a sampled production record inside your trusted boundary
def score_production_sample(question, answer, trace_id):
    judge = llm_judge("judge", open("evals/customer-answer-rubric.md").read(), threshold=0.8)
    report = evaluate(
        lambda _: answer,
        [{"name": trace_id, "input": question, "expected": question}],
        judge=judge,
    )
    if not report.results[0].passed:
        save_cases("evals/review-queue.jsonl", [{
            "name": trace_id, "input": question, "expected": "rubric>=0.8",
            "metadata": {"score": report.results[0].score,
                         "reason": report.results[0].judge_reason,
                         "answer": answer},
        }])
    return report
```

Reviewers work the queue, correct/add expected outcomes, and accepted cases
move into `evals/customer-questions.jsonl` for the next CI run. Track quality
over time by model/prompt version, tag and tenant; alert on sustained drops or
judge-score drift. Periodically re-run the offline suite on a fresh random
sample of production questions to detect distribution shift.

### Safety and incident response in production

Alongside the health alerts:

- watch guardrail block rates and PII/secret detector hits;
- keep a runbook: switch to a stricter guardrail/fallback model, disable a
  risky tool, roll back the prompt/model, quarantine affected tickets, preserve
  traces/run records/audit, then add the incident cases to eval + safety
  suites;
- retain run records, board trails, approvals and trace ids per your
  regulatory/retention policy.

---

## Step 6 — Model upgrades and cost/quality loop

When a new model or prompt arrives:

1. Add it as a binding in `CONFIG["models"]`; optionally explore it in
   Circuitry Studio first.
2. Run the offline suite (quality, reliability, safety, latency/cost) and
   compare to the current baseline (`Report.compare`/`pairwise_judge`).
3. Shadow/canary the candidate against real traffic; compare online scores
   and operational metrics.
4. Promote only when both offline and production evidence clear the gates;
   update the baseline and redeploy.

This loop is how “we tried a model in the editor and it looked better” turns
into an auditable decision an enterprise can defend.

---

## Roles and artifacts

| Role | Owns | Artifact |
|---|---|---|
| Application engineer | workflow/agent code, prompts, model bindings, tools | Python file in git, `CONFIG`, examples |
| Evaluation/QA owner | dataset quality, rubrics, judge calibration, baselines | `evals/*.jsonl`, rubric, baseline JSON, CI reports |
| Security/compliance | safety probes, guardrails, redaction/retention policy, sign-off | safety/guardrail reports, approval record |
| Ops/on-call | telemetry dashboards, SLOs/alerts, rollback/incident runbook | dashboards, alert rules, runbook |
| Product/design (optional Studio users) | prototyping flows/factories, trial runs/model exploration | canvas files, exported Python, questions for dataset |

---

## Illustrative release record

A release is easy to audit when the evidence is linked in one place:

- commit + generated file + model/prompt/config manifest,
- eval report (holdout pass rate, per-tag breakdown, cost/latency, flake rate),
- safety report + guardrail FPR/FNR + red-team notes,
- staging run trace links,
- rollback plan and approvers,
- production dashboards and alert thresholds.

---

## Quick reference

- [Evaluating your agent](evaluating-agents.md) — datasets, judges, types of evals, CI
- [Checking your agent is safe](checking-agent-safety.md) — probes, guardrails, red teaming
- [Monitoring your first agent](monitoring-agents.md) — local traces → metrics → OTLP
- [Integrations](integrations.md) — backends, identity, trackers, deploy, SIEM
- [In production](enterprise.md) — run records, approvals, schedules, retries, streaming, serving
- [Safety and governance](safety.md) — secrets, roles, OIDC, guardrails, audit
- [Deploying](deploy.md) — Circuitry cloud, AWS, GCP, Azure, Kubernetes
