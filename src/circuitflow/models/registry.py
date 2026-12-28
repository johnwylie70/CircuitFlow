"""Bindings: the name in the file -> a model that can be called.

The file names a binding (`model="builder"`); this module answers what that
is, where the server lives and which environment variable holds the key. The
rules, in order:

- CONFIG from the flow's own module wins, so one file carries its settings
  and two files in one process can use different models;
- a provider's conventional variable is used when no `key:` is given
  (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, …), which is why generated files
  normally contain no credential plumbing at all;
- a custom `base_url` (a LAN server, a proxy) needs no key unless the server
  asks for one;
- a CLI provider needs no key — it uses its own login.

Everything fails loudly and by name: the binding, the provider, the variable.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Mapping, Optional

from .base import AuthError, CircuitFlowError, Model, ModelNotFound, UnsupportedProvider
from .cli import DEFAULT_COMMANDS, CliModel
from .ollama import OllamaModel
from .openai_compat import BASE_URLS, OpenAICompatModel, normalise_base_url

#: The variable each provider already uses. Generated files rely on these.
CONVENTIONAL_KEYS = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "google": "GEMINI_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "groq": "GROQ_API_KEY",
    "mistral": "MISTRAL_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "xai": "XAI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "together": "TOGETHER_API_KEY",
    "fireworks": "FIREWORKS_API_KEY",
}

#: Providers whose servers live on the public internet and therefore need a key.
CLOUD_PROVIDERS = set(CONVENTIONAL_KEYS)

#: Providers that are local by construction.
LOCAL_PROVIDERS = {"ollama", "local", "lmstudio", "vllm", "llamacpp", "cli"}

#: Built in this build.
BUILT = {"openai", "ollama", "cli", "local", "lmstudio", "vllm", "llamacpp", "fake"}
BUILT |= CLOUD_PROVIDERS

_default_config: Dict[str, Any] = {}


def configure(config: Optional[Mapping[str, Any]]) -> None:
    """Set the process-wide default (the runner and power users use this)."""
    global _default_config
    _default_config = dict(config or {})


def bindings(config: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    config = _default_config if config is None else config
    section = (config or {}).get("models") or {}
    if not isinstance(section, dict):
        raise ModelNotFound("CONFIG['models'] must be a dict of bindings")
    return section


def _entry(name: str, config: Optional[Mapping[str, Any]]) -> Any:
    section = bindings(config)
    if name in section:
        return section[name]
    # `name@prod` / `name@2` resolves a registered model version/alias from the
    # local state ledger (or the configured StateStore hook) into its binding.
    if "@" in name:
        try:
            from .. import state as _state

            resolved = _state.resolve_model_binding(name)
            if resolved:
                return resolved
        except Exception as exc:
            raise ModelNotFound(
                "model version %r could not be resolved from the state ledger: %s"
                % (name, exc)
            ) from exc
        raise ModelNotFound(
            "model version %r is not in the state ledger — package/register it, "
            "or check the version/alias name with `circuitflow models list`"
            % name
        )
    # A literal model id is tolerated for hand-written files (the README's
    # `model="gpt-4o-mini"`), but only when the name cannot be a binding:
    # a bare identifier with bindings defined is a typo, and says so.
    if section and ":" not in name and "/" not in name:
        raise ModelNotFound(
            "model binding %r is not in CONFIG['models'] (have: %s)"
            % (name, ", ".join(sorted(section)) or "none")
        )
    return {"model": name}


def _env_key(entry: Mapping[str, Any], provider: str, environ: Mapping[str, str]) -> Optional[str]:
    named = entry.get("key")
    if named:
        value = environ.get(str(named))
        if not value:
            raise AuthError(
                "binding key %r names the environment variable %r, which is empty"
                % (entry.get("model"), named)
            )
        return value
    variable = CONVENTIONAL_KEYS.get(provider)
    if variable:
        return environ.get(variable) or None
    return None


def _make_base(
    name: str,
    config: Optional[Mapping[str, Any]] = None,
    environ: Optional[Mapping[str, str]] = None,
) -> Model:
    """Resolve one binding (or literal model id) into a model object."""
    environ = os.environ if environ is None else environ
    entry: Any = _entry(name, config)
    if isinstance(entry, str):
        entry = {"model": entry}
    if not isinstance(entry, dict):
        raise ModelNotFound("model binding %r must be a dict or a string" % name)

    provider = str(entry.get("provider") or "openai").lower()
    model_id = str(entry.get("model") or entry.get("name") or name)
    if not entry.get("provider") and model_id in DEFAULT_COMMANDS:
        provider = "cli"  # model="claude-code" / "opencode" / "codex" / "gemini" names the CLI itself
    base_url = str(entry.get("base_url") or "")
    timeout = float(entry.get("timeout") or (900.0 if provider == "cli" else 120.0))

    if provider == "fake":
        from .fake import FakeModel

        return FakeModel.from_binding(dict(entry))

    if provider in ("apple-intelligence", "appleintelligence", "apple"):
        raise CircuitFlowError(
            "Apple Intelligence has no standalone pip API — it runs on-device "
            "in Circuitry's bundled runtimes, not in a pip-installed process. "
            "Bind a cloud, local or CLI model instead (see docs/models.md)")

    if provider in ("anthropic", "google", "gemini"):
        key = _env_key(entry, provider if provider != "gemini" else "google", environ)
        if key is None and not base_url:
            raise AuthError(
                "no credential for %r: set %s in the environment, or register the "
                "model in the editor — the file itself never carries the key"
                % (name, CONVENTIONAL_KEYS.get(provider, "the provider's API key")))
        if provider == "anthropic":
            from .anthropic import AnthropicModel

            return AnthropicModel(
                model=model_id, base_url=base_url or "https://api.anthropic.com",
                api_key=key, timeout=timeout, window=entry.get("window"),
                max_tokens=int(entry.get("max_tokens") or 4096))
        from .google import GoogleModel

        return GoogleModel(
            model=model_id,
            base_url=base_url or "https://generativelanguage.googleapis.com",
            api_key=key, timeout=timeout, window=entry.get("window"))

    if provider not in BUILT:
        raise UnsupportedProvider(
            "provider %r is not built yet (binding %r) — available: %s"
            % (provider, name, ", ".join(sorted(BUILT)))
        )

    if provider == "cli":
        command = entry.get("command")
        # {"provider": "cli", "cli": "claude-code", "model": "sonnet", "effort": "high"}
        # or the older {"provider": "cli", "model": "claude-code"} spelling.
        cli_name = str(entry.get("cli") or (model_id if model_id in DEFAULT_COMMANDS else "claude-code"))
        inner_model = entry.get("model") if entry.get("cli") else (
            None if model_id in DEFAULT_COMMANDS else model_id)
        return CliModel(
            model=cli_name,
            command=list(command) if command else None,
            timeout=timeout,
            cwd=entry.get("cwd"),
            env=dict(entry.get("env") or {}),
            window=entry.get("window"),
            executable=entry.get("path") or entry.get("executable"),
            model_id=str(inner_model) if inner_model else None,
            effort=str(entry["effort"]) if entry.get("effort") else None,
        )

    if provider == "ollama":
        return OllamaModel(
            model=model_id,
            base_url=base_url,
            timeout=timeout,
            window=entry.get("window"),
        )

    key = _env_key(entry, provider, environ)
    if key is None and provider in CLOUD_PROVIDERS and not base_url:
        variable = CONVENTIONAL_KEYS.get(provider, "the provider's API key")
        raise AuthError(
            "no credential for %r: set %s in the environment, or register the "
            "model in the editor — the file itself never carries the key"
            % (name, variable)
        )
    if provider in ("local", "lmstudio", "vllm", "llamacpp") and not base_url:
        raise ModelNotFound(
            "binding %r needs a base_url (host:port of the server)" % name
        )
    return OpenAICompatModel(
        model=model_id,
        base_url=base_url or BASE_URLS.get(provider, ""),
        api_key=key,
        provider=provider,
        timeout=timeout,
        window=entry.get("window"),
        headers=dict(entry.get("headers") or {}),
        effort=str(entry["effort"]) if entry.get("effort") else None,
    )



# ── binding policy wrappers: budget + fallback (docs/models.md Costs) ──────

class BudgetModel:
    """Caps one model instance's total token spend (`budget_tokens=`).

    Every reply's usage is counted; once the cap is reached the next
    call raises CircuitFlowError instead of spending more. The cap is
    per instance — hold one model object (`models.get(name)` once) for
    a process-wide budget, or accept the per-step cap a fresh make()
    implies. Either way it is stated, not implicit.
    """

    def __init__(self, inner, budget_tokens: int) -> None:
        from ..budget import Budget

        self._inner = inner
        self._budget = Budget(int(budget_tokens))
        self.name = getattr(inner, "name", "model")
        self.window = getattr(inner, "window", None)
        self.supports_tools = bool(getattr(inner, "supports_tools", False))

    @property
    def budget_tokens(self) -> int:
        return self._budget.cap or 0

    @budget_tokens.setter
    def budget_tokens(self, value: int) -> None:
        self._budget.cap = int(value)

    @property
    def spent_tokens(self) -> int:
        return self._budget.used

    def complete(self, messages, tools=None, **kwargs):
        if self._budget.exceeded:
            raise CircuitFlowError(
                "model %r budget exhausted: %d/%d tokens spent (budget_tokens= in the binding)"
                % (self.name, self.spent_tokens, self.budget_tokens))
        reply = self._inner.complete(messages, tools, **kwargs)
        usage = getattr(reply, "usage", None)
        tokens = int(getattr(usage, "total_tokens", 0) or 0)
        if tokens:
            self._budget.record({"input": tokens})
        return reply

    def stream_complete(self, messages, tools=None, **kwargs):
        for event in self._inner.stream_complete(messages, tools, **kwargs):
            if event.get("type") == "reply":
                usage = getattr(event["reply"], "usage", None)
                tokens = int(getattr(usage, "total_tokens", 0) or 0)
                if tokens:
                    self._budget.record({"input": tokens})
            yield event

    def session(self, *args, **kwargs):  # CLI delegation passthrough
        return self._inner.session(*args, **kwargs)


class FallbackModel:
    """Primary, then a fallback binding on rate-limit/provider failure.

    Only RateLimit and ProviderDown fall through — an auth or shape
    error is a configuration bug the fallback would only disguise.
    """

    def __init__(self, primary, fallback) -> None:
        self._primary = primary
        self._fallback = fallback
        self.name = getattr(primary, "name", "model")
        self.window = getattr(primary, "window", None)
        self.supports_tools = bool(getattr(primary, "supports_tools", False)
                                   and getattr(fallback, "supports_tools", False))

    def complete(self, messages, tools=None, **kwargs):
        from .base import ProviderDown, RateLimit

        try:
            return self._primary.complete(messages, tools, **kwargs)
        except (RateLimit, ProviderDown):
            return self._fallback.complete(messages, tools, **kwargs)

    def stream_complete(self, messages, tools=None, **kwargs):
        from .base import ProviderDown, RateLimit

        try:
            iterator = iter(self._primary.stream_complete(messages, tools, **kwargs))
            first = next(iterator)
        except StopIteration:
            return
        except (RateLimit, ProviderDown):
            yield from self._fallback.stream_complete(messages, tools, **kwargs)
            return
        yield first
        yield from iterator

    def session(self, *args, **kwargs):
        return self._primary.session(*args, **kwargs)


def make(
    name: str,
    config: Optional[Mapping[str, Any]] = None,
    environ: Optional[Mapping[str, str]] = None,
) -> Model:
    """Resolve one binding into a model object, applying binding policy.

    Policy keys on the binding beyond provider/model: `budget_tokens=`
    caps this instance's total spend, `fallback="<binding name>"` answers
    from another binding when the primary is rate-limited or down.
    """
    model = _make_base(name, config, environ)
    try:
        entry = _entry(name, config)
    except Exception:
        entry = {}
    if not isinstance(entry, dict):
        entry = {"model": entry}
    fallback_name = entry.get("fallback")
    if fallback_name:
        model = FallbackModel(model, make(str(fallback_name), config, environ))
    budget = entry.get("budget_tokens")
    if budget:
        model = BudgetModel(model, int(budget))
    try:
        from ..telemetry import instrument_model, is_configured

        if is_configured():
            provider_label = entry.get("provider") or (
                "cli" if entry.get("cli") or str(entry.get("model") or name) in DEFAULT_COMMANDS else None
            )
            model = instrument_model(
                model,
                provider=str(provider_label) if provider_label else None,
                model_id=str(entry.get("model") or name),
            )
    except Exception:
        pass
    return model

def get(name: str) -> Model:
    """The process-configured binding (after `configure(CONFIG)`)."""
    return make(name)


def binding_model(entry: Any) -> Model:
    """Build a model from a binding DICT directly (no name lookup).

    The board-panel path: config.json carries `{cli, model, effort}` (or a
    hosted `{model, provider, base_url, effort}`) assembled from the panel
    selections, and the plant resolves it through exactly the same
    construction a CONFIG binding takes.
    """
    if isinstance(entry, str):
        entry = {"model": entry}
    if not isinstance(entry, dict):
        raise ModelNotFound("model binding must be a dict or a string — got %r" % (entry,))
    return make("__binding__", {"models": {"__binding__": entry}})


def resolve(
    binding: Any,
    module_globals: Mapping[str, Any],
    step_name: str = "this step",
) -> Model:
    """A decorator's `model=` -> a model: an instance, or a name in the file's CONFIG."""
    if isinstance(binding, Model) or hasattr(binding, "complete"):
        return binding
    name = str(binding)
    config = module_globals.get("CONFIG")
    if not isinstance(config, dict):
        config = {}
    section = config.get("models") or {}
    if not section:
        # No file CONFIG: the process-configured bindings answer, else the
        # name is read literally (a bare CLI name, a model id).
        if name == "default" and "default" not in bindings():
            raise ModelNotFound(
                "%s has no model configured: add CONFIG = {'models': {'default': "
                "{'provider': ..., 'model': ...}}} to the file, or name one in "
                "model=..." % step_name
            )
        return make(name)
    return make(name, config)
