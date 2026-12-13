"""Opt-in debug logging for the whole library, on stdlib `logging`.

Silent by default: importing circuitflow attaches a NullHandler to the
`circuitflow` logger and nothing is printed or written. Debugging is an
explicit opt-in, either in code:

    from circuitflow import configure_logging
    configure_logging("DEBUG")                          # stderr
    configure_logging("DEBUG", filename="factory.log")  # a file

…or from the environment (checked once at import):

    CIRCUITFLOW_LOG=DEBUG CIRCUITFLOW_LOG_FILE=factory.log python my_factory.py

What gets logged: plant lifecycle (claims, passes, gate dispositions,
spec splits), connection-cycle backoff, board actions and split
failures, model/provider failures, and web-search provider refusals —
ids, counts, provider names and truncated error text. Prompts, ticket
notes and credentials are never logged.
"""

from __future__ import annotations

import logging
import os
import sys
from typing import Any, List, Optional, Union

logger = logging.getLogger("circuitflow")
logger.addHandler(logging.NullHandler())

_configured: List[logging.Handler] = []

_LEVELS = {
    "CRITICAL": logging.CRITICAL,
    "ERROR": logging.ERROR,
    "WARNING": logging.WARNING,
    "WARN": logging.WARNING,
    "INFO": logging.INFO,
    "DEBUG": logging.DEBUG,
    "NOTSET": logging.NOTSET,
}


def get_logger(name: Optional[str] = None) -> logging.Logger:
    """A child logger: `get_logger("factory")` → `circuitflow.factory`."""
    return logging.getLogger("circuitflow.%s" % name) if name else logger


def _parse_level(level: Union[str, int, None]) -> int:
    if isinstance(level, int):
        return level
    text = str(level or "").strip()
    if text.upper() in _LEVELS:
        return _LEVELS[text.upper()]
    try:
        return int(text)
    except ValueError:
        raise ValueError(
            "unknown log level %r (expected one of: %s)"
            % (level, ", ".join(sorted(_LEVELS)))) from None


def configure_logging(level: Union[str, int, None] = None, *,
                      filename: Optional[str] = None,
                      stream: Any = None) -> logging.Logger:
    """Turn circuitflow logging on. Calling this is the opt-in.

    Level resolution: the `level` argument, else `CIRCUITFLOW_LOG` in the
    environment, else DEBUG. Output goes to `filename` when given (else
    `CIRCUITFLOW_LOG_FILE` from the env), otherwise to `stream` (stderr
    by default). Re-calling replaces the previously configured handler.
    Returns the `circuitflow` logger.
    """
    resolved_level = level
    if resolved_level is None:
        resolved_level = os.environ.get("CIRCUITFLOW_LOG") or "DEBUG"
    path = filename or os.environ.get("CIRCUITFLOW_LOG_FILE")
    for handler in _configured:
        logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass
    _configured.clear()
    handler: logging.Handler
    if path:
        handler = logging.FileHandler(path, encoding="utf-8")
    else:
        handler = logging.StreamHandler(stream if stream is not None else sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logger.addHandler(handler)
    _configured.append(handler)
    logger.setLevel(_parse_level(resolved_level))
    logger.propagate = False
    return logger


if os.environ.get("CIRCUITFLOW_LOG") or os.environ.get("CIRCUITFLOW_LOG_FILE"):
    configure_logging()
