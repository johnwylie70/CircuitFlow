# Service Connectors

CircuitFlow ships with **hundreds of services already defined — out of the box.**
Google Sheets, Slack, GitHub, Stripe, Twilio, Notion, HubSpot, Airtable, Shopify
and more: each is one `api()` call away, from a catalogue that grows by pull
request. No connectors to install, no per-service code to write.

**Not sure what's available? [Browse & search the catalogue](https://johnwylie70.github.io/circuitry-services/)** —
every provider, its operations and logos, searchable in the browser; connecting to
any of them is a single `api()` call.

## One line per service

```python
from circuitflow import api

# Google Sheets — append a row
sheets = api("google-sheets", token_env="GOOGLE_TOKEN")
sheets.appendRow(spreadsheetId="abc123", range="Sheet1!A:C",
                 valueInputOption="RAW", body={"values": [["Done", "2026-12-22"]]})

# Slack — post to a channel
slack = api("slack", token_env="SLACK_TOKEN")
slack.postMessage(body={"channel": "#ops", "text": "Deploy finished"})

# Twilio — send an SMS
twilio = api("twilio", token_env="TWILIO_TOKEN")
twilio.sendSms(AccountSid="AC123", body={"To": "+15551234567", "From": "+15550000000", "Body": "Build failed"})

# Stripe — charge a customer
stripe = api("stripe", token_env="STRIPE_TOKEN")
stripe.createCharge(body={"amount": 2000, "currency": "usd", "customer": "cus_123"})

# GitHub — open an issue
github = api("github", token_env="GITHUB_TOKEN")
github.createIssue(owner="acme", repo="widgets", body={"title": "Checkout is down", "labels": ["bug"]})
```

A chain is just calls in sequence — a new row alerts Slack and logs to Airtable:

```python
row = sheets.appendRow(spreadsheetId="abc123", range="Sheet1!A:C",
                       valueInputOption="RAW", body={"values": [[input["status"]]]})
slack.postMessage(body={"channel": "#ops", "text": f"New row: {row}"})
api("airtable", token_env="AIRTABLE_TOKEN").createRecords(
    baseId="app123", tableIdOrName="Log", body={"records": [{"fields": {"status": input["status"]}}]})
```

Hand a whole service to an agent with `.tools`:

```python
@agent(model="fast", tools=github.tools)
def triage(issue: dict) -> str:
    'Triage a GitHub issue: reply with the next step.'
```

The call runs once at module load; the operations are attribute access — no
per-call lookup, no network until you call one.

## The catalogue

Connectors live in a public catalogue repo: one folder per service holding a
compact spec, an icon, and its auth scheme. **Adding a service is a 15-minute
PR** — a spec file, an icon slug, and metadata; CI parses, lints and smoke-tests
it and stamps it *last verified*. No per-service code is ever written: the spec
is data, and `api()` generates the call from it.

The same catalogue feeds Circuitry Studio's integrations gallery, so a connector
defined once works in both the visual editor and the Python library.

## Credentials stay in the environment

`token_env` names the environment variable holding the credential. The catalogue
never carries secrets — the file names the variable, the environment supplies the
value. A service whose host is private is rejected by default (an SSRF guard);
your own intranet API opts in with `allow_private=True`.

## When a call fails

Plugin calls raise **typed errors**, not error dicts — `ApiAuthError`,
`ApiRateLimit` (with `retry_after`), `ApiNotFound`, `ApiNetwork`. At an agent's
tool seam these become error text the model sees, so it can retry or explain.
`preflight(["github", "stripe"])` probes every service before a run and reports
green/red, so a dead credential surfaces before work begins.

## See also

- [Integrations](integrations.md) — the enterprise systems you operate
- [Node functions](nodes.md) — the built-in families behind canvas nodes
- [API reference](api-runtime.md#circuitflowservices) — `api`, `probe`, `preflight` and the `ApiError` hierarchy