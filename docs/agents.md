# Agents


`@agent` turns a function into one model step: a prompt, some material, an
optional set of tools, and a result. It has its own disposable context — it
does not remember the last call.

```python
from circuitflow import agent

@agent(model="fast")
def classify(ticket: dict) -> str:
    'Is this ticket urgent, normal or spam?'

severity = classify({"subject": "Server down", "body": "Everything is offline"})
```

`model=` names a binding in the file's `CONFIG` (see [Models](models.md) —
including CLI agents and `models.probe()` for the exact model/effort names
each CLI accepts).

There are exactly two ways a workflow talks to a model here, and this
page is one of them. `@agent` is a single step with a disposable
context; `@harness` (next page) is a working session with a standing
brief, granted tools, and several rounds of work. Everything
conversational is one or the other, with whatever history you choose to
hold. There is no third, chat-shaped link to learn. Underneath, both
resolve the same bindings through `circuitflow.models`, which stays
available for direct calls when you really do want raw messages out.

- The **docstring is the prompt**. Keep prompts as versioned files beside
  the step with `@agent(model="fast", prompt_file="prompts/classify.md")`
  (resolved relative to the function's file; precedence prompt_file >
  `system=` > docstring).
- The **arguments are the material**: a single value is sent as JSON, several
  are sent as `{"args": [...], "kwargs": {...}}`.
- The **return annotation decides the result**: `str` is the text, `dict` and
  `list` parse JSON (code fences tolerated), `int`/`float`/`bool` convert.
- A model that returns prose ends the step. A model that asks for tools keeps
  going, up to `max_steps` (default 20).

## Streaming tokens

When a UI needs the reply as it is generated, `@agent(on_token=...)`
forwards each text delta as the provider streams it — the step still
returns the finished, coerced result, and tool-calling replies stream
too (fragments assemble into the final reply):

```python
@agent(model="fast", on_token=lambda delta: print(delta, end="", flush=True))
def draft(ticket: dict) -> str:
    'Draft a reply.'
```

Providers without `stream_complete()` simply call `complete()` —
`on_token` then fires once with the full text. Direct model use
streams the same way: `model.stream_complete(messages)` yields
`{"type": "text", "delta": …}` events closing with
`{"type": "reply", "reply": Reply}`.

## Skills

Filesystem packages of standing expertise — a folder with `SKILL.md`
(frontmatter `name`/`description`, then the instructions) — load into
the prompt by pointing `skills=` at them. Versioned with the project
like briefs; editing expertise never touches flow code:

```python
@agent(model="fast", skills=["skills/billing", "skills/tone"])
def support(ticket: dict) -> str: ...
```

`@harness(..., skills=[...])` appends the same sections to the brief.
Load anywhere with `circuitflow.skills.load_skills(path)`.

## Guardrails

Validators at the seams, as plain callables — your pydantic schema, a
moderation client, a deny-list. Input guards run on the material
before the model is called; output guards on the coerced result:

```python
@agent(model="fast",
       input_guards=[lambda m: "ticket too long" if len(str(m)) > 4000 else None],
       output_guards=[reject_secrets])
def classify(ticket: dict) -> str:
    'Is this ticket urgent, normal or spam?'
```

A guard answers `None`/`True` to pass, `False` or a reason string to
block — blocking raises `GuardBlocked` naming the step, the phase
(input/output) and your reason, and the model is never called for a
blocked input. A guard that raises anything else propagates as-is: a
buggy guard is your bug, loudly. Harnesses take the same idea at the
tool seam: `@harness(..., tool_guards=[...])` runs guards on every
tool result before the model sees it.

## Sessions and memory

One `@agent` call is one session: its own context, nothing remembered
from the last call. When a conversation must persist, hold it yourself
by passing the history in and keeping the reply:

```python
history = [{"role": "user", "content": "I moved house."}]
reply = support(history)                 # your step returns the new text
history.append({"role": "assistant", "content": reply})
```

The harness owns the longer version of this story: session compaction
when the window fills is under [Harness](harness.md#sessions-and-compaction).

For what an agent should *know* across sessions — a customer's
preferences, a device's history — `memory(key)` is a keyed notepad that
outlives the call: `remember()` files a note, `recall()` brings back the
closest ones, and `.tool()` hands the model the lookup:

```python
from circuitflow import memory

mem = memory("customer-42")                      # .circuitflow/memory.db
mem.remember("prefers email over phone")

@agent(model="default", tools=[mem.tool()])
def support(ticket: dict) -> str:
    "Answer the customer. Use recall for anything about them."
```

Recall is keyword-scored — the same honest default as the knowledge
stores. A vector index or your own memory service plugs in through
`memory(key, persist=...)` (a `remember`/`recall` contract), and
`PostgresMemory` shares one memory across processes.

## Tools

A tool is a function. Its schema is read from the signature and docstring:

```python
def lookup_order(orderId: str, include_items: bool = False) -> dict:
    """Look up an order by its ID.

    orderId: the order identifier
    include_items: include line items in the result
    """
    ...

@agent(model="default", tools=[lookup_order])
def support(ticket: dict) -> str:
    'Answer the customer. Use lookup_order for order questions.'
```

### An explicit schema

When a signature cannot say enough — a third-party callable, a renamed tool, a
JSON Schema you already have — use a `Tool`:

```python
from circuitflow import Tool

lookup = Tool(
    fn=lookup_order,
    name="lookup_order",
    description="Look up an order by its ID. Use when the user mentions one.",
    parameters={
        "type": "object",
        "properties": {"orderId": {"type": "string"}},
        "required": ["orderId"],
    },
)

@agent(model="default", tools=[lookup])
def support(ticket: dict) -> str: ...
```

Any object with a `.tools()` method also works, which is how an MCP server or a
tool registry plugs in.

### External tools: MCP servers and integrations

The reverse direction works too: `mcp.serve_stdio([lookup_order, …])`
exposes your own functions as an MCP server (stdio JSON-RPC, stdlib),
so any MCP client — ours or anyone's — can call them. Tools from an
external MCP server are one call — `mcp.tools(server_id)`
over stdio JSON-RPC (stdlib), registered by CONFIG or
`mcp.register_server(...)`. And an API endpoint described by its
OpenAPI manifest becomes callables and Tools through one integration
call — `load_plugin(manifest, token_env="…")` from
`circuitflow.plugin` (the module keeps the short internal name; what
you are connecting is an integration). Both return ordinary `Tool`s,
so they drop into `tools=[...]` unchanged. See
[Node functions](nodes.md) for the call shapes.

## Delegating to other agents

There is no handoff object to learn: an agent step calling another
step *is* the handoff, and plain Python decides who gets what. Three
shapes cover what other frameworks name as patterns:

```python
@agent(model="fast")
def triage_router(ticket: dict) -> str:
    'Reply with exactly one of: billing, bug, question.'

@flow
def triage(input: dict) -> dict:
    kind = triage_router(input)            # supervisor: classify, then route in code
    if kind == "billing":
        return billing_agent(input)        # specialist steps, called directly
    if kind == "bug":
        return bug_agent(input)
    return faq_agent(input)
```

- **Direct call:** a step hands its material to a specialist `@agent`
  or `@proc` and uses the result. Argument passing is the dict you
  build; return values come back as that step's coerced result.
- **Supervisor/router:** one `@agent` returns a label, and code branches.
  The routing decision stays readable, and resumable in a parked run,
  instead of hiding in a framework's handoff machinery.
- **Parallel team:** `gather(...)` specialists and join their results,
  or let a [factory](factory.md) run stations in parallel lanes over a
  board. That is the multi-agent pattern at plant scale.

## Knowledge

Attach stores and the agent can look things up:

```python
@agent(model="default", knowledge=["Product FAQ"])
def write_reply(ticket: dict) -> str:
    'Answer only from the product knowledge you are given.'
```

The store is announced in the prompt, a `search_<store>` tool is registered
for models that can call tools, and the top passages are pre-fetched for
models that cannot. See [Knowledge](knowledge.md).

## Procedures

A function marked `@proc` in the same module becomes a `proc_<name>` tool
automatically: the canvas's procedure behaviour, with no registration step:

```python
from circuitflow import proc

@proc(description="Look up an order by its ID. Use when the user mentions one.")
def lookup_order(orderId: str) -> dict: ...

@agent(model="default")
def support(ticket: dict) -> str:
    'Answer the customer. Use proc_lookup_order for order questions.'
```

Pass `procs=False` to turn the automatic exposure off for one agent. See
[Procedures](procedures.md).

## Failures

A tool that raises does not crash the step: the error text goes back to the
model, which can retry or explain. A missing tool is reported the same way. The
step stops at `max_steps` with `StepLimit`; provider errors surface by type
(`AuthError`, `RateLimit`, …).

## What it is not

An agent is not a harness. It has no project folder, no file or shell tools by
default, and no exit contract. When a step must do work rather than answer, use
[`@harness`](harness.md).
