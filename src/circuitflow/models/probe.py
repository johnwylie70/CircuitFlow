"""Ask a CLI agent what it accepts: its exact models and effort levels.

Model and effort names differ per CLI and per model — Claude Code takes
`--effort low|medium|high|xhigh|max`, OpenCode takes a `#variant` suffix,
Codex takes `-c model_reasoning_effort=…`, Gemini has no effort knob at all.
Guessing those names produces failures deep inside a subprocess. So:

    from circuitflow.models import probe
    info = probe("claude-code")
    info["models"]        # [{"id": "sonnet", "efforts": ["low", "medium", ...]}, ...]
    info["efforts"]       # the CLI's effort levels, as the CLI itself spells them

The probe runs the CLI's own listing/help surface (never a completion):
`claude --help` for its `--effort` choices and model aliases, `opencode
models` for its full provider/model list (variants ride the `#` suffix),
and the documented config values for Codex (its help advertises no list).
Results describe what THIS install accepts today; they are cached per
process like executable discovery.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from .discovery import find_executable
from .cli import EFFORTS_BY_CLI, _windows_launch

_BINARIES: Dict[str, str] = {
    "claude-code": "claude",
    "claude": "claude",
    "opencode": "opencode",
    "codex": "codex",
    "gemini": "gemini",
    "antigravity": "agy",
    "qwen": "qwen",
    "dsh": "dsh",
}

_CACHE: Dict[str, Dict[str, Any]] = {}


def _run(executable: str, args: List[str], timeout: float) -> str:
    try:
        result = subprocess.run(
            _windows_launch(executable, args), capture_output=True, text=True, timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout or result.stderr or ""


def parse_claude_help(text: str) -> Dict[str, Any]:
    """Effort choices + model aliases, read from `claude --help` itself."""
    efforts: List[str] = []
    match = re.search(r"--effort[^\n]*\n[^\n]*\(([^)]*)\)", text)
    if match:
        efforts = [w.strip() for w in match.group(1).split(",") if w.strip()]
    if not efforts:
        efforts = list(EFFORTS_BY_CLI.get("claude") or [])
    models: List[Dict[str, Any]] = []
    segment = re.search(r"--model <model>(.*?)(?:\n\s*-|\Z)", text, re.S)
    if segment:
        for alias in re.findall(r"'([a-z0-9][a-z0-9_-]*)'", segment.group(1)):
            models.append({"id": alias, "efforts": list(efforts)})
    return {"models": models, "efforts": efforts,
            "notes": "aliases from --help; a full model name also works"}


def model_ids_from_bytes(data: bytes) -> List[str]:
    """Exact numbered model ids embedded in a CLI binary, newest first per family.

    Claude Code's `--help` only advertises aliases ('sonnet'); the installed
    binary itself names the exact ids it accepts (claude-opus-5-5 and kin).
    """
    found = set()
    for raw in re.findall(rb"claude-(?:sonnet|opus|haiku|fable)-\d+(?:-\d+)*", data):
        model_id = raw.decode("ascii", "ignore")
        if model_id.endswith("-v1") or "mythos" in model_id:
            continue
        found.add(model_id.rstrip("-"))

    def sort_key(model_id: str) -> Any:
        # Newest first per family: (major, minor, dated-snapshot) — an 8-digit
        # trailing component is a snapshot date, not a minor version.
        parts = model_id.split("-")[2:]
        family = model_id.split("-")[1]
        major = int(parts[0]) if parts and parts[0].isdigit() else 0
        minor = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() and len(parts[1]) < 8 else 0
        dated = int(parts[-1]) if parts and len(parts[-1]) == 8 and parts[-1].isdigit() else 0
        return (family, major, minor, dated)

    return sorted(found, key=sort_key, reverse=True)


def parse_opencode_models(text: str) -> Dict[str, Any]:
    """`opencode models` lines are provider/model ids; `#variant` rides along."""
    models: List[Dict[str, Any]] = []
    variants: List[str] = []
    for line in text.splitlines():
        entry = line.strip()
        if not entry or entry.startswith(("USAGE", "DESCRIPTION", "GLOBAL", "FLAGS")) or " " in entry:
            continue
        base, _, variant = entry.partition("#")
        efforts = [variant] if variant else []
        models.append({"id": base, "efforts": efforts})
        if variant and variant not in variants:
            variants.append(variant)
    return {"models": models, "efforts": variants,
            "notes": "effort is the #variant suffix: --model provider/model#variant"}


def parse_agy_models(text: str) -> List[Dict[str, Any]]:
    """`agy models` lines are `<id>\\t<label>`; the banner line has no tab."""
    models: List[Dict[str, Any]] = []
    for line in text.splitlines():
        if "\t" not in line:
            continue
        model_id = line.split("\t", 1)[0].strip()
        if model_id:
            models.append({"id": model_id, "efforts": []})
    return models


def parse_generic_help(text: str) -> Dict[str, Any]:
    """A custom CLI: whatever --effort/--model choices its help advertises."""
    efforts: List[str] = []
    match = re.search(r"--effort[^\n]*\(([^)]*)\)", text)
    if match:
        efforts = [w.strip() for w in match.group(1).replace("|", ",").split(",") if w.strip()]
    return {"models": [], "efforts": efforts, "notes": "parsed from --help"}


def probe(cli: str, *, executable: Optional[str] = None, timeout: float = 30.0) -> Dict[str, Any]:
    """What does this CLI accept? Returns executable/models/efforts as its own words spell them."""
    key = "%s|%s" % (cli, executable or "")
    if key in _CACHE:
        return _CACHE[key]
    binary = _BINARIES.get(cli, cli)
    path = executable or find_executable(binary)
    result: Dict[str, Any] = {
        "cli": cli, "executable": path, "models": [], "efforts": [],
        "notes": "",
    }
    if not path:
        result["notes"] = "%r is not installed (not on PATH or in the usual install directories)" % binary
        _CACHE[key] = result
        return result
    if cli in ("claude-code", "claude"):
        parsed = parse_claude_help(_run(path, ["--help"], timeout))
        try:
            numbered = model_ids_from_bytes(Path(path).read_bytes())
        except OSError:
            numbered = []
        if numbered:
            parsed = {
                "models": [{"id": mid, "efforts": list(parsed["efforts"])} for mid in numbered],
                "efforts": parsed["efforts"],
                "notes": "exact numbered ids from this install's binary; aliases sonnet/opus/fable/haiku also accepted",
            }
    elif cli == "opencode":
        parsed = parse_opencode_models(_run(path, ["models"], timeout))
    elif cli == "codex":
        parsed = {"models": [], "efforts": list(EFFORTS_BY_CLI["codex"] or []),
                  "notes": "no list command; name any model with -m, effort via -c model_reasoning_effort"}
    elif cli == "gemini":
        parsed = {"models": [], "efforts": [],
                  "notes": "no effort setting; choose capability via the model (-m)"}
    elif cli == "antigravity":
        efforts = parse_generic_help(_run(path, ["--help"], timeout))["efforts"] \
            or list(EFFORTS_BY_CLI["antigravity"] or [])
        models = parse_agy_models(_run(path, ["models"], timeout))
        for model in models:
            model["efforts"] = list(efforts)
        parsed = {"models": models, "efforts": efforts,
                  "notes": "`agy models` ids (tab-separated); --effort levels from --help"}
    elif cli == "qwen":
        parsed = {"models": [], "efforts": [],
                  "notes": "no list command; name any model with -m; no effort knob"}
    elif cli == "dsh":
        parsed = {"models": [], "efforts": list(EFFORTS_BY_CLI["dsh"] or []),
                  "notes": "no list command; model/effort ride a per-run --patch overlay "
                           "(the agent-default-model row), never flags"}
    else:
        parsed = parse_generic_help(_run(path, ["--help"], timeout))
    result.update(parsed)
    _CACHE[key] = result
    return result


def clear_cache() -> None:
    _CACHE.clear()
