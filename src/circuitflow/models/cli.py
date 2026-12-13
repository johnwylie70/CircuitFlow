"""A CLI coding agent as a model — Claude Code, OpenCode and friends.

The CLI brings its own tools, its own login and its own context management,
so this adapter is deliberately thin: render the messages into one prompt, run
the command, return its answer. Tool schemas are NOT passed (a subprocess
cannot call our functions); the harness enforces its exit contract on the
returned text instead of on a tool call.

Where the executable lives is platform-specific and often off the PATH a
launcher hands us, so `discovery` searches the usual install directories and
remembers the answer for the life of the process.

Everything fails honestly: a missing binary names itself, a non-zero exit
carries the CLI's own message, and an empty answer is an error rather than an
empty string the loop would treat as "finished".
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..debuglog import get_logger
from .base import ModelReplyError, ProviderDown, Reply, Usage
from .discovery import find_executable

_log = get_logger("cli")

#: How each built-in command is invoked. `{prompt}` means the prompt is an
#: argument; without it the prompt goes on stdin (no argv length limit).
DEFAULT_COMMANDS: Dict[str, List[str]] = {
    "claude-code": ["claude", "-p"],
    "claude": ["claude", "-p"],
    "opencode": ["opencode", "run", "--format", "json"],
    "codex": ["codex", "exec"],
    "gemini": ["gemini", "-p"],
    # Antigravity cannot prompt headless, and its flags must precede the
    # -p prompt (Circuitry's runAgy argv, probed against agy itself).
    "antigravity": ["agy", "--dangerously-skip-permissions",
                    "--model", "{model}", "--effort", "{effort}", "-p", "{prompt}"],
    "qwen": ["qwen", "--yolo", "-p", "{prompt}"],
    # DeepSeek Harness: profile first, task on stdin, NDJSON out. Model and
    # effort ride a per-run --patch overlay (see _dsh_overlay), never flags.
    "dsh": ["dsh", "headless", "--json", "-"],
}

#: Effort levels each built-in CLI accepts, spelled as the CLI spells them.
#: `None` = dynamic per model (OpenCode variants); `[]` = no effort knob.
#: `models.probe()` reads the live values where the CLI lists them.
EFFORTS_BY_CLI: Dict[str, Any] = {
    "claude-code": ["low", "medium", "high", "xhigh", "max"],
    "claude": ["low", "medium", "high", "xhigh", "max"],
    "opencode": None,
    "codex": ["minimal", "low", "medium", "high", "xhigh"],
    "gemini": [],
    "antigravity": ["none", "low", "medium", "high", "xhigh", "max"],
    "qwen": [],
    "dsh": ["off", "low", "high", "max"],
}


def render_prompt(messages: Sequence[Dict[str, Any]]) -> str:
    """Flatten a conversation into the text a CLI receives.

    Roles stay visible so the CLI can tell the standing brief from the running
    material; tool results are labelled rather than silently merged.
    """
    parts: List[str] = []
    for message in messages:
        role = str(message.get("role") or "user").upper()
        content = message.get("content")
        if isinstance(content, (dict, list)):
            content = json.dumps(content, default=str)
        calls = message.get("tool_calls") or []
        if calls:
            made = []
            for call in calls:
                function = call.get("function") or {}
                made.append("%s(%s)" % (function.get("name"), function.get("arguments")))
            content = "%s\nCALLED: %s" % (content or "", "; ".join(made))
        parts.append("%s:\n%s" % (role, content or ""))
    return "\n\n".join(parts)


def _windows_launch(path: str, args: Sequence[str]) -> List[str]:
    """`.cmd`/`.bat` need cmd.exe; a native .exe runs directly."""
    if os.name != "nt":
        return [path, *args]
    if path.lower().endswith((".cmd", ".bat")):
        return ["cmd.exe", "/d", "/s", "/c", path, *args]
    return [path, *args]


def _parse_opencode(stdout: str) -> Reply:
    """`opencode run --format json` prints one JSON object per line."""
    texts: List[str] = []
    usage = Usage()
    finish = ""
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        kind = event.get("type")
        part = event.get("part") or {}
        if kind == "text":
            if part.get("text"):
                texts.append(str(part["text"]))
        elif kind == "step_finish":
            tokens = part.get("tokens") or {}
            usage = Usage(
                prompt_tokens=int(tokens.get("input") or 0),
                completion_tokens=int(tokens.get("output") or 0),
                total_tokens=int(tokens.get("input") or 0) + int(tokens.get("output") or 0),
            )
            finish = str(part.get("reason") or "")
    text = "\n".join(texts).strip()
    if not text:
        raise ModelReplyError(
            "opencode returned no text (stdout: %r)" % stdout[-300:].strip()
        )
    return Reply(text=text, usage=usage, finish_reason=finish, raw=stdout)


def _dsh_overlay(model_id: Optional[str], effort: Optional[str]) -> List[Dict[str, Any]]:
    """The --patch overlay for one `dsh headless` run (Circuitry's shape).

    The credential rows re-enable the store the shipped headless profile
    ignores. The model row replaces the whole agent-default-model config,
    provider included, so an effort only ever rides along with a model —
    an effort alone would move a user off their own default route.
    `model_id` is `provider/model`, or bare on dsh's DeepSeek route.
    """
    patches: List[Dict[str, Any]] = [
        {"id": "credentials", "disabled": False},
        {"id": "authorization", "disabled": False},
        {"id": "deepseek-account", "disabled": False},
    ]
    if model_id:
        provider, sep, model = model_id.partition("/")
        if not sep:
            provider, model = "deepseek-official", model_id
        config: Dict[str, Any] = {"provider": provider, "model": model}
        if effort:
            config["reasoningEffort"] = effort
        patches.append({"id": "agent-default-model", "config": config})
    return patches


def _parse_dsh(stdout: str) -> Reply:
    """`dsh headless --json` prints NDJSON events; the reply is the final text."""
    texts: List[str] = []
    final = ""
    usage = Usage()
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        kind = event.get("type")
        if kind == "text" and event.get("text"):
            texts.append(str(event["text"]))
        elif kind == "final":
            final = str(event.get("text") or "")
        elif kind == "error":
            raise ProviderDown(str(event.get("message") or "DeepSeek Harness reported an error"))
        elif kind == "status" and event.get("phase") == "step_end" and isinstance(event.get("usage"), dict):
            tokens = event["usage"]
            usage = Usage(
                prompt_tokens=int(tokens.get("inputTokens") or 0),
                completion_tokens=int(tokens.get("outputTokens") or 0),
                total_tokens=int(tokens.get("inputTokens") or 0) + int(tokens.get("outputTokens") or 0),
            )
    text = final.strip() or "\n\n".join(texts).strip()
    if not text:
        raise ModelReplyError(
            "dsh returned no text (stdout: %r)" % stdout[-300:].strip()
        )
    return Reply(text=text, usage=usage, finish_reason="stop", raw=stdout)


class CliModel:
    """A model that is a command-line agent."""

    supports_tools = False

    def __init__(
        self,
        model: str = "claude-code",
        command: Optional[Sequence[str]] = None,
        timeout: float = 900.0,
        cwd: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
        window: Optional[int] = None,
        executable: Optional[str] = None,
        model_id: Optional[str] = None,
        effort: Optional[str] = None,
    ) -> None:
        self.name = model
        self.command = list(command) if command else list(DEFAULT_COMMANDS.get(model, [model]))
        self.timeout = timeout
        self.cwd = cwd
        self.env = dict(env or {})
        self.executable = executable
        # Which of the CLI's own models to run, and how hard it should think.
        # Names differ per CLI — `models.probe(model)` reads the exact ones.
        self.model_id = model_id
        self.effort = effort
        if model in ("claude-code", "claude"):
            # The house Claude Code configuration: writing `model="claude-code"`
            # means Opus 5.5 thinking at high effort, unless a binding says
            # otherwise (`models.probe("claude-code")` lists the exact names).
            if self.model_id is None:
                self.model_id = "claude-opus-5-5"
            if self.effort is None:
                self.effort = "high"
        if effort:
            known = EFFORTS_BY_CLI.get(model, None)
            if known is not None and effort not in known:
                if not known:
                    raise ValueError(
                        "%r has no effort setting — choose capability via the model instead "
                        "(see models.probe(%r))" % (model, model)
                    )
                raise ValueError(
                    "effort %r is not a %s effort level (valid: %s) — models.probe(%r) lists the exact names"
                    % (effort, model, ", ".join(known), model)
                )
            if model == "opencode" and not model_id:
                raise ValueError(
                    "opencode effort is a variant of a model (--model provider/model#variant): set model_id too"
                )
        # The CLI owns its context; we do not compact for it.
        self.window = window

    def complete(
        self,
        messages: Sequence[Dict[str, Any]],
        tools: Optional[Sequence[Dict[str, Any]]] = None,
        **kwargs: Any,
    ) -> Reply:
        if not self.command:
            raise ProviderDown("no command configured for CLI model %r" % self.name)
        prompt = render_prompt(messages)
        argv, stdin = self._argv(prompt)
        overlay_path: Optional[str] = None
        if self.name == "dsh" and self.model_id:
            # No model flags exist on dsh: the choice rides a per-run
            # --patch overlay (0600: it can carry credential enablement).
            fd, overlay_path = tempfile.mkstemp(prefix="circuitflow-dsh-", suffix=".cordis.yml")
            with os.fdopen(fd, "w") as handle:
                json.dump(_dsh_overlay(self.model_id, self.effort), handle)
            os.chmod(overlay_path, 0o600)
            argv[2:2] = ["--patch", overlay_path]
        path = self._resolve(argv[0])
        launch = _windows_launch(path, argv[1:])
        environment = dict(os.environ)
        environment.update(self.env)
        try:
            result = subprocess.run(
                launch,
                input=stdin,
                capture_output=True,
                text=True,
                timeout=self.timeout,
                cwd=self.cwd,
                env=environment,
            )
        except subprocess.TimeoutExpired:
            _log.warning("CLI model %s timed out after %ss", self.name, self.timeout)
            raise ProviderDown(
                "CLI model %r did not finish within %ss" % (self.name, self.timeout)
            ) from None
        except OSError as exc:
            _log.warning("CLI model %s could not start: %s", self.name, str(exc)[:300])
            raise ProviderDown("CLI model %r could not start: %s" % (self.name, exc)) from None
        finally:
            if overlay_path:
                try:
                    os.unlink(overlay_path)
                except OSError:
                    pass
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()
            raise ProviderDown(
                "CLI model %r exited with %s: %s"
                % (self.name, result.returncode, " ".join(detail.split())[:300])
            )
        tool = os.path.basename(self.command[0]) if self.command else ""
        if tool == "opencode":
            return _parse_opencode(result.stdout)
        if tool == "dsh":
            return _parse_dsh(result.stdout)
        text = (result.stdout or "").strip()
        if not text:
            raise ModelReplyError("CLI model %r returned nothing" % self.name)
        return Reply(text=text, finish_reason="stop", raw=result.stdout)

    def _argv(self, prompt: str) -> Tuple[List[str], Optional[str]]:
        argv = list(self.command)
        if not any("{model}" in token or "{effort}" in token for token in argv):
            argv = argv + self._model_flags()
        built: List[str] = []
        for token in argv:
            value = token.replace("{model}", self.model_id or "").replace("{effort}", self.effort or "")
            if value == "" and token in ("{model}", "{effort}"):
                # An unset placeholder takes its flag with it — a dangling
                # "--model" with no value must never reach the CLI.
                if built and built[-1].startswith("-"):
                    built.pop()
                continue
            if value != "":
                built.append(value)
        argv = built
        if any("{prompt}" in token for token in argv):
            argv = [token.replace("{prompt}", prompt) for token in argv]
            return argv, None
        return argv, prompt

    def _model_flags(self) -> List[str]:
        """The model/effort flags spelled the way THIS cli spells them."""
        flags: List[str] = []
        if self.name in ("claude-code", "claude"):
            if self.model_id:
                flags += ["--model", self.model_id]
            if self.effort:
                flags += ["--effort", self.effort]
        elif self.name == "opencode":
            if self.model_id or self.effort:
                value = self.model_id or ""
                if self.effort:
                    value = "%s#%s" % (value, self.effort)
                flags += ["--model", value]
        elif self.name == "codex":
            if self.model_id:
                flags += ["-m", self.model_id]
            if self.effort:
                flags += ["-c", 'model_reasoning_effort="%s"' % self.effort]
        elif self.name == "gemini":
            if self.model_id:
                flags += ["-m", self.model_id]
        elif self.name == "antigravity":
            if self.model_id:
                flags += ["--model", self.model_id]
            if self.effort:
                flags += ["--effort", self.effort]
        elif self.name == "qwen":
            if self.model_id:
                flags += ["-m", self.model_id]
        # dsh: no flags exist — model/effort ride the per-run overlay.
        return flags

    def _resolve(self, executable: str) -> str:
        if self.executable:
            return self.executable
        if os.sep in executable or "/" in executable:
            if os.path.isfile(executable):
                return executable
            raise ProviderDown("CLI model %r is not runnable at %s" % (self.name, executable))
        found = find_executable(executable)
        if not found:
            raise ProviderDown(
                "CLI model %r is not installed: %r is not on PATH or in the usual "
                "install directories (set CIRCUITFLOW_%s_PATH to point at it)"
                % (self.name, executable, executable.upper().replace("-", "_"))
            )
        return found
