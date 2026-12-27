"""Every CLI command exposes its own --help (argparse-generated)."""

from __future__ import annotations

import argparse
import io
import contextlib

import pytest

from circuitflow_finetune.__main__ import build_parser, main


def _subcommands():
    parser = build_parser()
    action = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    return action


def test_top_level_help_lists_commands(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    for cmd in ("download", "search", "plan", "run", "export", "package", "deploy", "chat", "install", "serve", "doctor"):
        assert cmd in out


def test_every_subcommand_has_auto_help():
    action = _subcommands()
    helps = {choice.dest: choice.help for choice in action._choices_actions}
    for name, subparser in action.choices.items():
        assert helps.get(name), "subcommand %s is missing a help description" % name
        buffer = io.StringIO()
        with pytest.raises(SystemExit) as exc:
            with contextlib.redirect_stdout(buffer):
                subparser.parse_args(["--help"])
        assert exc.value.code == 0
        text = buffer.getvalue()
        assert "usage:" in text and "--help" in text
