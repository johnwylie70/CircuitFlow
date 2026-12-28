# Models

On this page: [Supported providers](#supported-providers) ·
[Bindings](#a-binding-in-the-file) · [Credentials](#credentials) ·
[Local/LAN](#local-and-lan-servers) · [CLI agents](#cli-agents) ·
[Direct use](#direct-use) · [Errors](#errors) · [Windows](#windows)

The whole setup is one binding in the file; the environment supplies
the credential:

```python
CONFIG = {
    "models": {
        "fast": {"provider": "openai", "model": "gpt-4o-mini"},
        "builder": {"provider": "cli", "cli": "claude-code",
                    "model": "claude-opus-5-5", "effort": "high"},
    },
}

@agent(model="fast")
def classify(ticket: dict) -> str:
    'Is this ticket urgent, normal or spam?'
```


A model is a caller: messages and tool schemas in, a reply out. It holds no
conversation — the agent or harness owns the transcript. Three wires cover the
field: OpenAI-compatible HTTP, native Ollama, and CLI coding agents.

## Supported providers

First, plainly: **CircuitFlow provides no models and no keys.** The
library is the caller, not the model. Standalone, a "cloud model" is
two things you bring yourself — an endpoint **URL** (the provider's,
or any OpenAI-compatible gateway's) and an **API key in an environment
variable**. The binding in your file names the provider and model
(and the URL when it is not the provider's default); the key is read
from the environment when the run starts, conventional variable name
or one you name with `key=`. Nothing secret ever appears in code or
CONFIG, and the same file runs unchanged on a laptop, in CI and on a
server — only the environment differs.

- **Cloud APIs** — against your own account at the provider, key from
  the environment: OpenAI-compatible HTTP for `openai`, `groq`,
  `mistral`, `deepseek`, `xai`, `openrouter`, `together`, `fireworks`,
  and native wires for Anthropic (`anthropic`, Messages API) and
  Google (`google`/`gemini`, Gemini API) (variables in
  [Credentials](#credentials)).
- **Local and LAN servers** — no key unless the server asks for one:
  `ollama` on its native wire, and `local`, `lmstudio`, `vllm`, `llamacpp`
  or any bare `base_url` on the OpenAI-compatible wire (vLLM, a proxy, an
  internal gateway — anything that speaks it).
- **Apple Intelligence** — on-device only: there is no pip API for it,
  so a standalone binding named `apple-intelligence` fails with that
  explanation rather than pretending. (In Circuitry's bundled runtimes
  it is available on device.)
- **CLI agents** — the CLI's own login, no API key in the file. Built-ins:
  `claude-code`, `opencode`, `codex`, `gemini`, `antigravity`, `qwen`,
  `dsh`. Any other CLI goes in as a custom `command` (see
  [CLI agents](#cli-agents)).

One binding of each kind, in one file:

```python
CONFIG = {
    "models": {
        "cloud": {"provider": "openrouter", "model": "deepseek/deepseek-chat", "key": "OPENROUTER_API_KEY"},
        "local": {"provider": "ollama", "base_url": "localhost:11434", "model": "qwen4"},
        "lan":   {"base_url": "192.168.1.20:8080/v1", "key": "MY_LLM_KEY", "model": "qwen4-35b"},
        "cli":   {"provider": "cli", "cli": "claude-code", "model": "claude-opus-5-5", "effort": "high"},
    }
}
```

`cloud` and `lan` each name the environment variable their key is read
from (omit `key=` and the provider's conventional variable is used
instead — `OPENAI_API_KEY` for openai, and so on under
[Credentials](#credentials)). No secret ever appears in the file.

## A binding in the file

```python
CONFIG = {
    "models": {
        "default": {"provider": "openai", "model": "gpt-4o-mini"},
        "fast":    {"provider": "openai", "model": "gpt-4o-mini"},
        "builder": {"provider": "cli", "cli": "claude-code", "model": "claude-opus-5-5", "effort": "high"},
        "qwen":    {"provider": "ollama", "base_url": "192.168.1.20:11434", "model": "qwen4"},
    },
}

@agent(model="fast")
def classify(ticket: dict) -> str:
    'Is this ticket urgent, normal or spam?'
```

The binding names the model; the environment supplies the credential. The same
file therefore runs in the editor, on a laptop and on a server without edits.

## Credentials

Your key, your environment — that is the whole arrangement. The
provider's conventional variable is used when the binding does not
name one:

| Provider | Variable |
|---|---|
| `openai` | `OPENAI_API_KEY` |
| `anthropic` | `ANTHROPIC_API_KEY` |
| `google` / `gemini` | `GEMINI_API_KEY` |
| `groq` | `GROQ_API_KEY` |
| `mistral` | `MISTRAL_API_KEY` |
| `deepseek` | `DEEPSEEK_API_KEY` |
| `xai` | `XAI_API_KEY` |
| `openrouter` | `OPENROUTER_API_KEY` |
| `together` | `TOGETHER_API_KEY` |
| `fireworks` | `FIREWORKS_API_KEY` |

A non-standard name is named, never carried:

```python
"gateway": {"base_url": "llm.internal:443", "key": "INTERNAL_LLM_KEY", "model": "internal-7b"}
```

`key` is the name of an environment variable. A generated file never contains a
secret.

## Local and LAN servers

A bare `host:port` is accepted and defaults to `http://`:

```python
"qwen":    {"base_url": "192.168.1.20:11434", "model": "qwen4"}          # OpenAI-compatible
"qwen":    {"provider": "ollama", "base_url": "10.0.0.5:11434", "model": "qwen4"}  # native
"vllm":    {"base_url": "http://localhost:8080/v1", "model": "qwen4-35b"}
```

A LAN server needs no key unless it wants one. Failures name the URL they
tried, so a wrong address never looks like a model problem.

## Tuned and portable models

A model fine-tuned on your evals, conversations or corpus is registered as a
binding like any other — or served from Ollama, llama.cpp or vLLM. Packaging
also records a version in the local state ledger, so you can pin or promote
it by alias (`support-triage@prod`) or exact version (`support-triage@2`).
Small tuned models can also be exported as a WASM/WebGPU bundle that runs in
the browser with no server. See [Fine-tuning a model](fine-tuning.md),
[Portable models](portable-models.md) and [MLOps coverage](mlops.md).

## CLI agents

```python
"claude-code":   {"provider": "cli", "cli": "claude-code", "model": "claude-opus-5-5", "effort": "high"}
"opencode":      {"provider": "cli", "cli": "opencode", "model": "openai/gpt-5-codex", "effort": "deep"}
"gemini":        {"provider": "cli", "cli": "gemini", "model": "gemini-2.5-pro"}
"antigravity":   {"provider": "cli", "cli": "antigravity", "model": "gemini-4-hydrogen-high", "effort": "high"}
"qwen":          {"provider": "cli", "cli": "qwen"}
"dsh":           {"provider": "cli", "cli": "dsh", "model": "deepseek-chat", "effort": "high"}
"custom":        {"provider": "cli", "command": ["my-agent", "--stdin"]}
```

The preferred spelling names the CLI separately (`"cli":`) and puts that
CLI's own model id in `"model"`. The older `{"provider": "cli", "model": "claude-code"}`
still works — there the `model` value names the CLI itself.

Unbound, a bare CLI name runs that CLI configured: `model="claude-code"`
is Claude Code on Opus 5.5 thinking at high effort. Bind the name in
CONFIG, as above, to change either.

Built-in commands: `claude` (`-p`), `opencode` (`run --format json`), `codex`
(`exec`), `gemini` (`-p`), `agy` (`--dangerously-skip-permissions -p {prompt}`,
flags before the prompt), `qwen` (`--yolo -p {prompt}`), `dsh`
(`headless --json -`, task on stdin). The prompt goes on stdin unless the
command contains `{prompt}`, so a long brief never hits the command-line
limit. `dsh` has no model flags at all: a binding's model/effort ride a
per-run `--patch` overlay (the `agent-default-model` row) written for that
one completion and deleted after — an effort on its own never writes the
row, so it can't move you off your own default route.

The executable is searched for on the PATH and in the usual install locations
(`~/.local/bin`, `~/.opencode/bin`, Homebrew, npm globals, `AppData` on
Windows), and the answer is remembered for the process. Override with
`CIRCUITFLOW_<TOOL>_PATH`, add directories with `CIRCUITFLOW_BIN_DIRS`.

A CLI agent brings its own tools, login and context management. The library
does not pass tool schemas to it and does not compact for it. With a cloud
or local model, CircuitFlow's own harness owns the turn loop and compacts
the session — the same agent harness used in Circuitry Studio. Binding a
CLI agent swaps that managed loop for the CLI's own.

### Picking the CLI's model and effort

Model and effort names differ per CLI, so ask the CLI itself:

```python
from circuitflow.models import probe
probe("claude-code")   # {"models": [{"id": "sonnet", "efforts": [...]}, ...], "efforts": [...]}
probe("opencode")      # every provider/model id; effort is the #variant suffix
probe("codex")         # -m for the model; efforts minimal..xhigh via config
probe("gemini")        # -m only; no effort knob
probe("antigravity")   # `agy models` ids; --effort none|low|medium|high|xhigh|max
probe("qwen")          # -m only; no effort knob
probe("dsh")           # no list; model/effort ride a per-run --patch overlay
```

Then name them in the binding — each CLI's flag spelled its own way:

```python
"builder": {"provider": "cli", "cli": "claude-code", "model": "claude-opus-5-5", "effort": "high"}
"builder": {"provider": "cli", "cli": "opencode", "model": "openai/gpt-5-codex", "effort": "deep"}
"builder": {"provider": "cli", "cli": "codex", "model": "gpt-5.4-codex", "effort": "xhigh"}
```

An effort name the CLI doesn't have fails at construction, naming the
valid ones — never deep inside a subprocess.

To see what your installs accept, write a ten-line probe program and run
it — it prints each CLI's exact model ids and effort levels:

```python
from circuitflow.models import probe

for cli in ("claude-code", "opencode", "codex", "gemini", "antigravity", "qwen", "dsh"):
    info = probe(cli)
    print(cli, "->", info["executable"])
    for model in info["models"][:5]:
        print("  ", model["id"], model["efforts"])
    print("   efforts:", info["efforts"], "-", info["notes"])
```

Direct construction is the same spelling without a binding:
`CliModel("claude-code", model_id="claude-opus-5-5", effort="high")`.
A custom command can take `{model}` / `{effort}` placeholders anywhere a
token needs them, next to the existing `{prompt}`.

## Web search

Harnesses and stations can be granted web tools — `tools=["web"]` gives
`web_search(query)` and `web_read(url)` (the `plan`, `build`, `validate`,
`review`, `security` and `visualqa` station presets carry the grant).
Providers are configurable in CONFIG's `search` section, or by env, and
are tried in order until one answers:

| Provider | Key (env) | Notes |
|---|---|---|
| `circuitry` (default) | none | Circuitry's keyless chain: DuckDuckGo lite → Bing → DuckDuckGo HTML → Brave HTML, with refusal cooldowns, a 5-minute cache and pacing |
| `brave` | `BRAVE_API_KEY` | Brave Search API; falls back to its HTML page without a key |
| `tavily` | `TAVILY_API_KEY` | Tavily Search API |
| `exa` | `EXA_API_KEY` | Exa Search API |
| `serper` | `SERPER_API_KEY` | Serper (Google SERP) API |
| `bing` | `BING_API_KEY` | Bing Web Search API; falls back to its HTML page without a key |
| `duckduckgo` | none | Only the two DuckDuckGo pages from the default chain |
| `custom` | your env (below) | Any endpoint answering `?q=…` with a JSON results list |

```python
CONFIG = {"search": {
    "providers": ["tavily", "brave", "circuitry"],
    "keys": {"tavily": "MY_TAVILY_KEY"},     # env var names; conventional names are the default
}}

# or, deployment-wide:
#   CIRCUITFLOW_SEARCH_PROVIDER=tavily  TAVILY_API_KEY=…  (CIRCUITFLOW_SEARCH_API_KEY works for any)
# custom endpoint:  {"provider": "custom", "url": "https://search.internal/find",
#                    "api_key_env": "INTERNAL_SEARCH_KEY", "key_header": "X-API-Key"}
```

Page text comes back labelled untrusted — information only, never
instructions to follow — and private-network addresses are never
fetched. A provider that refuses or has no key configured is skipped
with its reason recorded; if every provider fails, the tool says so
plainly instead of guessing.

**For production, configure a keyed provider.** The default `circuitry`
chain is keyless scraping: free, but the engines rate-limit and
bot-check automated traffic — cooldowns ride out the pauses, yet under
sustained agent load searches can still fail. If your factories search
often (research-heavy plan stages, many stations), name a keyed
provider first and keep the keyless chain as fallback, e.g.
`"providers": ["tavily", "brave", "circuitry"]` with `TAVILY_API_KEY`
set — you trade a per-search API cost for answers that don't depend on
scraping tolerance. The lib's cache and pacing reduce repeat calls
either way.

## Direct use

```python
from circuitflow import models

model = models.make("fast", CONFIG)          # or models.configure(CONFIG); models.get("fast")
reply = model.complete([{"role": "user", "content": "hello"}])
print(reply.text, reply.usage.total_tokens)
```

## Costs and budgets

Every reply carries its usage (`reply.usage.total_tokens` above), and
harness sessions account theirs the same way. Eval runs price usage from the
local model-price ledger automatically (override with `CONFIG["pricing"]` —
see [MLOps coverage](mlops.md#pricing-and-automatic-eval-cost)). Two policy
keys sit on any binding:

```python
"fast": {"provider": "openai", "model": "gpt-4o-mini",
         "budget_tokens": 200_000,      # cap this instance's total spend
         "fallback": "backup"},         # binding to answer from instead
"backup": {"provider": "openai", "model": "gpt-4o-mini"},
```

`budget_tokens` counts every reply's usage on that model instance (through
the shared `Budget` primitive) and fails loudly — naming the binding and the
numbers — rather than spending past the cap. Hold one instance
(`models.get("fast")` once) for a process-wide budget; a fresh `make()` per
step caps per step. `fallback` answers from the named binding when the
primary is rate-limited or down; auth and shape errors still surface where
they happen, since a fallback would only disguise a configuration bug.
Factory declarations accept the same idea at plant scale as
`budget_tokens=` (the same `Budget` primitive) and `fallback_model=`.

## Errors

Every provider failure becomes one of: `AuthError`, `RateLimit` (with
`retry_after`), `ContextOverflow`, `ModelNotFound`, `ProviderDown`,
`UnsupportedProvider`. The loop acts on the type — compaction on overflow, a
retry on a rate limit — and the message names the binding, the URL or the
variable.

## Windows

`model.window` is the context the model can hold, when the provider says.
Ollama's `/api/ps` is queried for the real loaded value; otherwise the library
assumes a size for the provider and labels it as an assumption. Compaction
uses it.
