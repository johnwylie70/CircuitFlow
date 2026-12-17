# Integrations

CircuitFlow's core is standard-library-only, with open, documented seams and
standard protocols so it fits the enterprise systems a team already runs:
OpenTelemetry/OTLP for observability, OIDC/SSO and pluggable auth for identity,
Postgres for shared board storage, Jira and GitHub for issue tracking, OTLP
collectors and cloud deployment targets for operations, and stdlib logging
handlers for SIEM/cloud logging.

You do not need any platform account for your first eval or trace: start with
[Evaluating your agent](evaluating-agents.md) and
[Monitoring your first agent](monitoring-agents.md). Come to this page when you want
results in the dashboards, identity systems, trackers and clouds your team
already operates — and see [Taking an agent to production](agent-lifecycle.md)
for the team rollout/evidence playbook that ties it together.

This page is the connector matrix and setup guide. Each section links the
detailed page. Nothing here is hosted or gated by CircuitFlow: you bring your
accounts and endpoints; credentials stay in the environment.

---

## Observability and APM

CircuitFlow emits OpenTelemetry traces and metrics (flow runs/nodes, `gen_ai.*`
model spans, agent/harness/guardrail spans, eval metrics). Any OTLP-compatible
backend works without vendor-specific code. Full instrumentation details are in
[Monitoring your first agent](monitoring-agents.md).

```python
from circuitflow.telemetry import configure_telemetry

configure_telemetry(
    service_name="support-triage",
    otlp_endpoint="https://<your-collector-or-vendor-otlp-endpoint>",
    resource_attributes={"deployment.environment": "production"},
)
```

Standard OpenTelemetry environment variables work for exporter authentication
and tuning (`OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_EXPORTER_OTLP_HEADERS`,
`OTEL_SERVICE_NAME`, ...). For the CLI, set `CIRCUITFLOW_OTEL` to `1`/an
endpoint or pass `--otel`.

| System | Seam / integration | Notes |
|---|---|---|
| **OpenTelemetry Collector** | OTLP/HTTP or OTLP/gRPC exporter | Point one collector at CircuitFlow, fan out to any backend below |
| **Jaeger** | OTLP -> collector/Jaeger | Trace backend; standard OTLP |
| **Grafana Cloud / Tempo** | OTLP endpoint + basic auth headers via `OTEL_EXPORTER_OTLP_HEADERS` | Traces and metrics |
| **Datadog** | Datadog OTLP intake endpoint + API key header via `OTEL_EXPORTER_OTLP_HEADERS` | Or Datadog Agent OTLP receiver |
| **Honeycomb** | OTLP endpoint + team API key header | Native OTLP |
| **New Relic** | OTLP endpoint + license/API key header | Native OTLP |
| **Dynatrace** | OTLP endpoint + API token header | Native OTLP |
| **Splunk Observability** | OTLP endpoint + access token header | Native OTLP |
| **Elastic / OpenSearch APM** | OTLP through collector or Elastic APM OTLP | Traces/metrics |
| **AWS** | ADOT Collector / X-Ray / CloudWatch; OTLP endpoint or AWS SDK exporter configured in the collector | ECS/EKS/Lambda-friendly |
| **Azure** | Azure Monitor / Application Insights via OTLP exporter or collector exporter | Configure exporter in collector or your OTel SDK pipeline |
| **Google Cloud** | Cloud Trace / Cloud Monitoring via OTLP collector exporter or GCP exporter | Configure exporter in collector or your OTel SDK pipeline |
| **Langfuse** | OTLP endpoint (`https://cloud.langfuse.com/api/public/otel` with Langfuse auth headers) | LLM traces; `gen_ai.*` attributes |
| **Arize Phoenix** | OTLP endpoint (Phoenix server `/v1/traces`) | LLM evaluation/observability |
| **LangSmith** | OTLP endpoint (LangSmith OTEL ingress) or LangChain exporter | Trace/eval workflows |

Most backends are reached by exporting OTLP to a collector or directly with
their OTLP endpoint and auth headers in `OTEL_EXPORTER_OTLP_*` environment
variables; CircuitFlow's `configure_telemetry(otlp_endpoint=...)` builds the
HTTP exporter from the `[otel]` extra. For gRPC or a vendor-specific exporter,
configure your OTel SDK provider and pass it via
`configure_telemetry(tracer_provider=..., meter_provider=...)` or
`tracer=`/`meter=`.

Logs: use [Logging](logging.md) with stdlib handlers or
`telemetry.otel_log_handler(...)` to bridge the `circuitflow` logger into your
OTel log pipeline (see below for cloud/SIEM sinks).

---

## Evaluation and LLM observability platforms

Eval reports are portable data, and eval runs can also emit OpenTelemetry
metrics. See [Evaluating your agent](evaluating-agents.md) and
[Checking your agent is safe](checking-agent-safety.md).

Export from the CLI or library:

```bash
# JSON / JUnit / HTML report
circuitflow eval agent.py --entry agent --dataset evals/cases.jsonl \
  --output reports/eval.json              # .xml/.junit or .html also work

# Report plus OTel metrics (pass_rate, cases, duration) to your backend
circuitflow eval agent.py --entry agent --dataset evals/cases.jsonl --otel
```

In Python: `report.to_dict()`, `report.write_json(...)`,
`report.write_junit(...)`, `report.write_html(...)`; `load_cases`/`save_cases`
handle JSON/JSONL/CSV datasets; `Report.compare(baseline)` gives fixed/
regressed cases and deltas for CI gates.

| System | How to connect | Notes |
|---|---|---|
| **Promptfoo** | Export/import cases as JSON/JSONL; run CircuitFlow evals alongside or wrap Promptfoo assertions via a custom `judge=` callable | Dataset interchange + CI gates |
| **Braintrust** | Log `report.to_dict()`/case results with Braintrust SDK in a wrapper around `evaluate(...)`; import datasets as JSONL | Keep CircuitFlow eval loop, push results/experiments |
| **Langfuse** | OTLP traces/metrics via `configure_telemetry(otlp_endpoint=...)` + log eval reports as datasets/scores through Langfuse SDK | `gen_ai.*` spans map naturally |
| **Arize Phoenix** | OTLP export to Phoenix server; export JSON/JSONL reports for eval datasets | Traces + evals |
| **W&B Weave** | Log reports via Weave SDK wrapper or ingest JSONL; use OTel for traces | Experiments/dashboards |
| **MLflow** | Log `report.to_dict()` metrics/artifacts (`mlflow.log_metrics`, `log_artifact`) around `circuitflow eval --output`; OTLP traces via collector | Tracking/registry |
| **Ragas / DeepEval** | Use their metrics inside a CircuitFlow `judge=` callable; save cases/results as JSONL/JSON | Combine rag/metric judges with CircuitFlow datasets/CI |
| **Prompt evaluation pipelines (custom)** | `load_cases`, `evaluate`, `Report.to_dict`/JSON export, `circuitflow eval` exit codes | No vendor lock-in |

CircuitFlow ships the open eval core and standard exports; vendor SDK uploads
are a few lines in your CI or wrapper script rather than bundled dependencies.

---

## Identity and access

- **OIDC bearer verification** — `factory(...).serve(oidc={"issuer": ...,
  "audience": ...})` verifies RS256 JWTs against the issuer's JWKS using
  stdlib only (expiry/issuer/audience checked; keys cached per kid). The board
  role comes from the token's role claim. Works with Entra ID, Okta, Auth0,
  Google Workspace, Keycloak, Ping, and any OIDC-compliant IdP. See
  [Safety and governance](safety.md).
- **Per-user board logins** — `serve(users={...})` with `operator`/`viewer`
  roles; `password=`/`CIRCUITFLOW_BOARD_PASSWORD` for a shared login.
- **Webhook auth** — `serve` dialects accept `token=` or `auth=callable` for
  your API-key/JWT verifier; fails closed with 401.
- **SSO browser login** — the browser redirect dance belongs to your IdP proxy
  in front; CircuitFlow verifies the token/headers it hands over.

---

## Issue tracking and boards

- **Jira** — mirror issues into the Jira lane via factory config/panel
  (`jira={"enabled": True, "site": ..., "project": ...}`); credentials from
  `JIRA_EMAIL` and `JIRA_API_TOKEN`. See [Jira and GitHub issues](issues.md).
- **GitHub** — mirror repo issues into the Issues lane
  (`github={"enabled": True, "repo": "owner/name", ...}`); private repos use
  `GH_TOKEN` or your `gh` login.
- **Boards** — `SqliteBoard` for one machine; `PostgresBoard` (the `postgres`
  extra) for shared multi-replica deployments on RDS, Cloud SQL, Azure
  Database for PostgreSQL, Neon or Supabase; custom board objects implement
  the `Board` protocol for internal systems. See [The board](board.md).

---

## Cloud and deployment targets

CircuitFlow deploys flows, factories and Fleet Managers to Circuitry cloud or
your own cloud account with the same CLI shape. See [Deploying](deploy.md).

| Target | Command shape |
|---|---|
| Circuitry cloud machines | `circuitflow factory deploy my_factory.py --machine builds` |
| AWS | `circuitflow deploy triage.py --provider aws --target lambda --region ...`; factories via ECS Express Mode (`--enterprise`) |
| Google Cloud | `circuitflow deploy triage.py --provider gcp --region ...` (Cloud Run); factories with `--job`/`--min-instances` |
| Azure | `circuitflow deploy triage.py --provider azure --location ...` (Container Apps) |
| Kubernetes | `circuitflow deploy triage.py --provider kubernetes --namespace ...` |
| Circuitry cloud APIs | `circuitflow deploy triage.py` (webhook API) |

`--dry-run` writes the bundle and resolved target without changing anything;
every deploy result names its cleanup command.

---

## Logging, SIEM and cloud log sinks

`configure_logging(level, handlers=[...])` installs any stdlib or third-party
`logging.Handler` as-is on the `circuitflow` logger. See [Logging](logging.md)
for the library log fields and environment variables.

| System | Handler / approach |
|---|---|
| **OpenTelemetry logs** | `telemetry.otel_log_handler(...)` (requires `[otel]`; uses OTLP/HTTP log exporter) |
| **AWS CloudWatch** | `watchtower.CloudWatchLogHandler` as a handler |
| **Google Cloud Logging** | `google.cloud.logging.handlers.StructuredLogHandler` / `CloudLoggingHandler` |
| **Azure Monitor / Event Hub** | Azure SDK logging handler or a custom handler forwarding JSON records |
| **Datadog / Splunk / Elastic / New Relic** | Use their logging handler, or JSON stdout/stderr handler with your platform's agent/collector |
| **SIEM via syslog/HTTP** | Any stdlib `logging.Handler` (`SysLogHandler`, `HTTPHandler`) |

Logs never contain prompts, ticket notes or credentials; outputs and traces
are redacted by default unless you explicitly opt in (`include_output=True`,
`capture_content=True`).

---

## Quick reference

| Need | Page |
|---|---|
| Traces, metrics, OTLP setup, propagation | [Monitoring your first agent](monitoring-agents.md) |
| Accuracy, reliability, judges, datasets, CI gates | [Evaluating your agent](evaluating-agents.md) |
| Safety probes, guardrail metrics, red-teaming | [Checking your agent is safe](checking-agent-safety.md) |
| Run records, pauses, schedules, retries, streaming, serving | [In production](enterprise.md) |
| Secrets, roles, OIDC, guardrails, audit | [Safety and governance](safety.md) |
| Cloud deploys | [Deploying](deploy.md) |
| Library logs and handlers | [Logging](logging.md) |
| CLI commands and flags | [CLI reference](cli.md) |
