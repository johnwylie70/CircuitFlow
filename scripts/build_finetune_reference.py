#!/usr/bin/env python3
"""Regenerate docs/finetune-cli.md and docs/finetune-api.md from the package.

Run after changing package commands/API (use Python 3.12: argparse's help
formatting differs between Python versions):
    python3.12 scripts/build_finetune_reference.py
"""
from __future__ import annotations

import argparse
import contextlib
import inspect
import io
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "packages" / "finetune" / "src"))

from circuitflow_finetune import __all__ as PUBLIC_NAMES  # noqa: E402
from circuitflow_finetune.__main__ import build_parser  # noqa: E402
import circuitflow_finetune as cf  # noqa: E402


def _capture(argv):
    os.environ["COLUMNS"] = "80"  # stable argparse wrapping across terminals/CI
    buf = io.StringIO()
    parser = build_parser()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            parser.parse_args(argv)
        except SystemExit:
            pass
    return buf.getvalue().rstrip()


def build_cli_page() -> str:
    parser = build_parser()
    action = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    helps = {choice.dest: (choice.help or "") for choice in action._choices_actions}
    lines = [
        "# Fine-tune CLI reference",
        "",
        "Auto-generated from `build_parser()` — run `python3 scripts/build_finetune_reference.py`",
        "after changing commands. Every command also works as `circuitflow-finetune <cmd>`",
        "or `python -m circuitflow_finetune <cmd>`, and each accepts `--help`.",
        "",
        "## Overview",
        "",
        "```text",
        _capture(["--help"]),
        "```",
    ]
    for name, sub in action.choices.items():
        lines += ["", "## `%s`" % name, "", helps.get(name, ""), "", "```text", _capture([name, "--help"]), "```"]
    return "\n".join(lines) + "\n"


def _describe(obj):
    doc = inspect.getdoc(obj) or ""
    for line in doc.splitlines():
        line = line.strip()
        if line:
            return line
    return ""


def build_api_page() -> str:
    functions, classes, others = [], [], []
    for name in PUBLIC_NAMES:
        if not hasattr(cf, name):
            continue
        obj = getattr(cf, name)
        if inspect.isclass(obj):
            try:
                sig = str(inspect.signature(obj))
            except (TypeError, ValueError):
                sig = "(...)"
            classes.append((name, "class %s%s" % (name, sig), _describe(obj)))
        elif inspect.isfunction(obj) or inspect.isbuiltin(obj) or inspect.ismethod(obj):
            try:
                sig = str(inspect.signature(obj))
            except (TypeError, ValueError):
                sig = "(...)"
            functions.append((name, "%s%s" % (name, sig), _describe(obj)))
        else:
            others.append((name, repr(obj)[:120], ""))
    lines = [
        "# Fine-tune API reference",
        "",
        "Auto-generated from `circuitflow_finetune.__all__` — run",
        "`python3 scripts/build_finetune_reference.py` after changing the public API.",
        "Install with `pip install \"circuitflow[finetune]\"`; import",
        "`from circuitflow_finetune import fine_tune, download_model, ...`.",
        "",
        "## Functions",
        "",
    ]
    for name, sig, desc in functions:
        lines += ["### `%s`" % name, "", "```python", sig, "```", "", desc, ""]
    lines += ["## Classes", ""]
    for name, sig, desc in classes:
        # "class" in the heading keeps class anchors distinct from same-named
        # functions (e.g. ScoreCard vs scorecard()).
        lines += ["### class `%s`" % name, "", "```python", sig, "```", "", desc, ""]
    if others:
        lines += ["## Constants and other names", ""]
        for name, value, desc in sorted(others):
            lines.append("- `%s` — %s%s" % (name, value, (" — " + desc) if desc else ""))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    (ROOT / "docs" / "finetune-cli.md").write_text(build_cli_page(), encoding="utf-8")
    (ROOT / "docs" / "finetune-api.md").write_text(build_api_page(), encoding="utf-8")
    print("wrote docs/finetune-cli.md and docs/finetune-api.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
