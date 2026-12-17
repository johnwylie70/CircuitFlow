# Safety and governance

The design rule behind all of it: credentials and approvals are
environment and configuration, never code, and never logged.

## Secrets and credentials

- Providers read keys from the environment (`OPENAI_API_KEY`, and the
  `CIRCUITFLOW_*` variables tabled in [Models](models.md)); bindings in
  `CONFIG` name *where* a credential lives, never carry one.
- `env("NAME")` is the in-flow spelling — the value comes from the
  process environment at run time.
- Logs and run records never contain prompts, ticket notes or
  credentials (see [API](api.md) on logging); run-record outputs are
  data the flow returned, stored as JSON, redactable by store policy.

## Access and approvals

- **Factory gate** — `gate="human"` parks each finished pass at the
  Review lane; nothing ships without a person approving (or sending it
  back, which routes the loop-back). See [Factory](factory.md).
- **Board login** — `factory(...).serve()` is loopback-only by default;
  a non-loopback bind requires a password (shared `password=` /
  `CIRCUITFLOW_BOARD_PASSWORD`, or per-user `users=`). Roles: `operator`
  does everything; `viewer` can read the board but every change —
  moves, gate dispositions, config — answers 403. Deliberately two
  roles, not an identity platform; your SSO still belongs in front.
- **Webhook token** — serve dialects accept a shared-token gate
  (`token=` or `CIRCUITFLOW_WEBHOOK_TOKEN`, header
  `X-CircuitFlow-Token`); mismatch is a 401 before the flow runs.
- **Auth hook** — every serve dialect accepts `auth=`: your callable
  (your JWT/OIDC verifier, API-key lookup) receives the request info
  and must return truthy; falsy or raising fails closed with 401. The
  verifier itself is your SDK — circuitflow owns the seam, not your
  identity provider. See [Serving APIs & workers](serving.md#serving-apis-and-auth).
- **SSO/OIDC (header tokens)** — `serve(oidc={"issuer": …, "audience":
  …})` accepts `Authorization: Bearer` tokens from your identity
  provider, verified RS256 against its JWKS with stdlib only (no JWT
  dependency; expiry/issuer/audience checked, keys cached per kid).
  The board role comes from the token's role claim — valid token with
  no recognized role is a viewer. The browser login dance (redirect
  flows) still belongs to your IdP proxy in front; this is the
  verified-token seam it can hand headers to.

## Guardrails and sandboxing

- **Tool grants** — a harness touches only the tools it is granted
  (`tools=["files", "shell", …]`); every path resolves inside its
  project folder and nowhere else. Factory lanes run in separate
  worktrees. See [Harness](harness.md).
- **Exit validation** — harness exit operations are validated by the
  lib; a session that ends without a valid exit fails loudly.
- **Shell sandbox (opt-in)** — `sandbox=` on a harness contains the
  shell where the code runs: `"docker"` (anywhere Docker runs),
  `"auto"` (the host's OS sandbox — Seatbelt/macOS, bubblewrap or
  systemd-run/Linux, Job Objects/Windows — falling through what the
  host has and warning if it lands on the local shell), or your own
  object with `run(command, cwd, timeout)` — the microVM seam — or a
  sandbox *service* (`sandbox={"backend": "service", "endpoint": …}`:
  project uploaded, command run in their isolation, changed files
  synced back with escaping paths rejected).
  The default shell is still the host's, and worktree isolation is
  still not an OS sandbox — neither is described as stronger than
  it is. Full treatment: [Sandboxing](sandbox.md).
- **Guardrail hooks** — your validators at the seams: `@agent(...,
  input_guards=[...], output_guards=[...])` runs callables on the
  material going in and the result coming out; `@harness(...,
  tool_guards=[...])` runs them on every tool result. A guard returns
  `None`/`True` to pass, `False` or a reason string to block with
  `GuardBlocked` naming step, phase and reason. Your existing
  validators plug in unchanged — see [Agents](agents.md#guardrails).
- **Safety evaluation** — probe packs, PII/secret/toxicity detectors, a
  safety judge, and guardrail scoring (block rate, false-positive rate)
  live in [Checking your agent is safe](checking-agent-safety.md). Telemetry
  records guardrail blocks as spans and counters
  ([Monitoring your first agent](monitoring-agents.md)).

## Audit

- **Run records** — every `circuitflow run` keeps its events, inputs
  and result in the run store ([In production](enterprise.md)):
  "what did that run do, step by step" is answerable after the fact.
- **Board trails** — ticket moves, gate holds and station outcomes are
  recorded on the board; the opt-in lib log narrates plant lifecycle
  without prompts or credentials ([API](api.md)).
