"""`@harness` — a coding agent as one step.

A harness is a step with a standing brief, a project folder, a curated tool
set and named ways to finish. Unlike `@agent`, it does not answer a question:
it does work, and it ends by calling one of its exit operations.

    @harness(brief_file="briefs/build.md", tools=["files", "shell"], project=".")
    def build(ticket: dict) -> dict: ...

The decorator resolves the brief (file first), binds the tools to the project
folder, and returns the exit payload as a dict with `exit`, `steps`, `usage`,
`compacted` and `trace` alongside it. Nothing is printed: a harness is
headless, and whatever calls it decides how to show the trace.
"""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Sequence, TypeVar

from ..models.base import CircuitFlowError
from ..models.registry import resolve as resolve_model
from .exit import ExitDefinition, resolve_definitions
from .session import Session, SessionResult, material_text
from .tools import Workspace, build_tools, expand_grants

F = TypeVar("F", bound=Callable[..., Any])


def _module_dir(fn: Callable[..., Any]) -> Path:
    filename = fn.__globals__.get("__file__")
    return Path(filename).resolve().parent if filename else Path.cwd()


def _brief_text(
    brief: Optional[str],
    brief_file: Optional[str],
    module_dir: Path,
    fn: Callable[..., Any],
) -> str:
    if brief_file:
        path = Path(brief_file)
        if not path.is_absolute():
            path = module_dir / path
        if not path.is_file():
            raise CircuitFlowError(
                "brief file for %r does not exist: %s" % (fn.__name__, path)
            )
        return path.read_text(encoding="utf-8")
    if brief:
        return brief
    return inspect.getdoc(fn) or ""


def harness(
    _fn: Optional[F] = None,
    *,
    model: Any = "default",
    brief: Optional[str] = None,
    brief_file: Optional[str] = None,
    context: Optional[str] = None,
    tools: Iterable[str] = ("files", "shell"),
    project: str = ".",
    exits: Optional[Sequence[str]] = None,
    max_steps: int = 20,
    max_nudges: int = 2,
    context_share: float = 0.55,
) -> Any:
    """Decorator: a function that runs a headless coding-harness session."""

    def decorate(fn: F) -> F:
        module_dir = _module_dir(fn)
        prompt = _brief_text(brief, brief_file, module_dir, fn)
        if not prompt.strip():
            raise CircuitFlowError(
                "@harness %r needs a brief: pass brief=, brief_file=, or write a docstring"
                % fn.__name__
            )
        root = Path(project).expanduser()
        if not root.is_absolute():
            root = module_dir / root
        grants = expand_grants(tools)
        definitions = resolve_definitions(exits)

        def run(*args: Any, **kwargs: Any) -> Any:
            provider = resolve_model(model, fn.__globals__, fn.__name__)
            workspace = Workspace(root)
            session = Session(
                provider,
                prompt,
                context=context,
                tools=build_tools(workspace, grants),
                workspace=workspace,
                exits=definitions,
                max_steps=max_steps,
                max_nudges=max_nudges,
                context_share=context_share,
            )
            result: SessionResult = session.run(material_text(args, kwargs))
            return result.as_dict()

        run.__name__ = fn.__name__
        run.__qualname__ = fn.__qualname__
        run.__doc__ = fn.__doc__
        run.__module__ = fn.__module__
        setattr(
            run,
            "__circuitflow_harness__",
            {
                "model": model if isinstance(model, str) else getattr(model, "name", ""),
                "brief_file": brief_file,
                "brief": prompt,
                "tools": grants,
                "project": str(root),
                "exits": [definition.name for definition in definitions],
            },
        )
        return run  # type: ignore[return-value]

    return decorate(_fn) if _fn is not None else decorate
