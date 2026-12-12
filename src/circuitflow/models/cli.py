"""A CLI coding agent as a model — Claude Code, OpenCode and friends.

The CLI brings its own tools, its own login and its own context management,
so this adapter is deliberately thin: render the messages into one prompt, run
the command, return its output. Tool schemas are NOT passed (a subprocess
cannot call our functions); the harness enforces its exit contract on the
returned text instead of on a tool call.

Platform-gated and honestly failed: a missing binary says so, with the name it
looked for, rather than looking like a model error.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from typing import Any, Dict, List, Optional, Sequence

from .base import ModelReplyError, ProviderDown, Reply

#: How the built-in commands are invoked; `{prompt}` is stdin, not argv.
DEFAULT_COMMANDS = {
    "claude-code": ["claude", "-p"],
    "claude": ["claude", "-p"],
    "opencode": ["opencode", "run"],
    "codex": ["codex", "exec"],
    "gemini": ["gemini", "-p"],
}


def render_prompt(messages: Sequence[Dict[str, Any]]) -> str:
    """Flatten a conversation into the text a CLI receives.

    Roles stay visible so the CLI can tell the standing brief from the running
    material; tool results are labelled rather than silently merged.
    """
    parts: List[str] = []
    for msg in messages:
        role = str(msg.get("role") or "user").upper()
        content = msg.get("content")
        if isinstance(content, (dict, list)):
            content = json.dumps(content, default=str)
        if msg.get("tool_calls"):
            calls = [
                "%s(%s)" % (c.get("function", {}).get("name"), c.get("function", {}).get("arguments"))
                for c in msg["tool_calls"]
            ]
            content = "%s\nCALLED: %s" % (content or "", "; ".join(calls))
        parts.append("%s:\n%s" % (role, content or ""))
    return "\n\n".join(parts)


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
    ) -> None:
        self.name = model
        self.command = list(command) if command else list(DEFAULT_COMMANDS.get(model, [model]))
        self.timeout = timeout
        self.cwd = cwd
        self.env = dict(env or {})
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
        executable = self.command[0]
        if shutil.which(executable) is None:
            raise ProviderDown(
                "CLI model %r is not installed: %r is not on PATH"
                % (self.name, executable)
            )
        prompt = render_prompt(messages)
        environment = dict(os.environ)
        environment.update(self.env)
        try:
            result = subprocess.run(
                self.command,
                input=prompt,
                capture_output=True,
                text=True,
                timeout=self.timeout,
                cwd=self.cwd,
                env=environment,
            )
        except subprocess.TimeoutExpired:
            raise ProviderDown(
                "CLI model %r did not finish within %ss" % (self.name, self.timeout)
            ) from None
        except OSError as exc:
            raise ProviderDown("CLI model %r could not start: %s" % (self.name, exc)) from None
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()
            raise ProviderDown(
                "CLI model %r exited with %s: %s"
                % (self.name, result.returncode, " ".join(detail.split())[:300])
            )
        text = (result.stdout or "").strip()
        if not text:
            raise ModelReplyError("CLI model %r returned nothing" % self.name)
        return Reply(text=text, finish_reason="stop", raw=result.stdout)
