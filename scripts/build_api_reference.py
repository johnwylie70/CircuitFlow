#!/usr/bin/env python3
"""Generate the API Reference page (docs/api.md) from the live public API.

Every public module/class/function/method is listed with its signature,
parameter table, docstring and (where applicable) methods/attributes. The
generated markdown is committed so docs work offline (GitHub Pages, the
Circuitry mirror, file://), like the rest of docs/.

Run from the repository root:

    python scripts/build_api_reference.py
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
import re
import sys
import types
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import circuitflow  # noqa: E402

SKIP_MODULES = {"__main__", "fleet_ui"}
MAX_CONST_REPR = 140


def slug(text: str) -> str:
    """Match DocsContent.tsx headingId so the Contents links work in-app."""
    value = re.sub(r"[^\w\s-]", "", text.lower()).strip()
    return re.sub(r"\s+", "-", value)


def _clean_doc(text: str, indent: int = 0) -> str:
    text = inspect.cleandoc(text or "").strip()
    if not text:
        return ""
    return "\n".join((" " * indent + line) if line else "" for line in text.splitlines())


def _cell(value: Any) -> str:
    text = str(value).replace("|", "\\|").replace("\n", " ")
    return text


def _annotation(annotation: Any) -> str:
    if annotation is inspect.Signature.empty:
        return ""
    if isinstance(annotation, str):
        return annotation
    try:
        return inspect.formatannotation(annotation)
    except Exception:
        return str(annotation)


def _render_params_sig(params: List[inspect.Parameter]) -> str:
    parts: List[str] = []
    saw_pos_only = False
    kw_marker = False
    for p in params:
        if p.kind == inspect.Parameter.POSITIONAL_ONLY:
            saw_pos_only = True
        elif saw_pos_only:
            parts.append("/")
            saw_pos_only = False
        if p.kind == inspect.Parameter.VAR_POSITIONAL:
            text = "*" + p.name
            kw_marker = True
        elif p.kind == inspect.Parameter.VAR_KEYWORD:
            if not kw_marker:
                parts.append("*")
                kw_marker = True
            text = "**" + p.name
        else:
            if p.kind == inspect.Parameter.KEYWORD_ONLY and not kw_marker:
                parts.append("*")
                kw_marker = True
            text = p.name
        if p.annotation is not inspect.Parameter.empty:
            ann = _annotation(p.annotation)
            if ann:
                text += ": " + ann
        if p.default is not inspect.Parameter.empty:
            text += " = " + repr(p.default)
        parts.append(text)
    if saw_pos_only:
        parts.append("/")
    return "(" + ", ".join(parts) + ")"


def _signature_params(obj: Any) -> Tuple[str, List[inspect.Parameter]]:
    try:
        signature = inspect.signature(obj)
    except (TypeError, ValueError):
        return "", []
    params = []
    for p in signature.parameters.values():
        if p.name in ("self", "cls"):
            continue
        params.append(p)
    return _render_params_sig(params), params


def _return_annotation(obj: Any) -> str:
    try:
        annotation = inspect.signature(obj).return_annotation
    except (TypeError, ValueError):
        return ""
    if annotation is inspect.Signature.empty or annotation is None:
        return "" if annotation is inspect.Signature.empty else "None"
    return _annotation(annotation)


def _params_table(params: List[inspect.Parameter]) -> List[str]:
    if not params:
        return []
    lines = [
        "| Parameter | Type | Default | Kind |",
        "|---|---|---|---|",
    ]
    for p in params:
        default = "" if p.default is inspect.Parameter.empty else _cell(repr(p.default))
        kind = p.kind.name.lower().replace("_", " ")
        lines.append(
            "| `%s` | %s | %s | %s |"
            % (_cell(p.name), _cell(_annotation(p.annotation)), default, kind)
        )
    lines.append("")
    return lines


def _doc_block(obj: Any) -> List[str]:
    doc = inspect.getdoc(obj)
    if not doc:
        return []
    lines = doc.splitlines()
    # Put fenced code blocks / indented examples into Markdown-friendly form.
    out: List[str] = []
    in_code = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            out.append(line)
        elif not in_code and re.match(r"^(?:>>>|\.\.\.)", stripped):
            out.append("    " + line)
        else:
            out.append(line)
    return out + [""]


def _format_function(name: str, fn: Any, display_name: str = "") -> List[str]:
    out: List[str] = [f"### {display_name or name}", "", "```python"]
    sig, params = _signature_params(fn)
    ret = _return_annotation(fn)
    prefix = "async def" if inspect.iscoroutinefunction(fn) else "def"
    out.append(f"{prefix} {name}{sig}" + (f" -> {ret}" if ret else ""))
    out.extend(["```", ""])
    out.extend(_params_table(params))
    doc = _doc_block(fn)
    if doc:
        out.extend(doc)
    return out


def _class_methods(cls: type) -> List[Tuple[str, Any, str]]:
    members: List[Tuple[str, Any, str]] = []
    try:
        items = list(cls.__dict__.items())
    except Exception:
        return []
    for name, member in items:
        if name.startswith("_") and name not in ("__call__", "__init__"):
            continue
        if name == "__dict__":
            continue
        kind = ""
        if isinstance(member, property):
            kind = "property"
            members.append((name, member, kind))
        elif isinstance(member, classmethod):
            kind = "classmethod"
            members.append((name, member.__func__, kind))
        elif isinstance(member, staticmethod):
            kind = "staticmethod"
            members.append((name, member.__func__, kind))
        elif inspect.isfunction(member):
            kind = "method"
            members.append((name, member, kind))
        elif isinstance(member, (int, float, str, bool, tuple, list, dict, set)):
            if name.isupper() and not name.startswith("_"):
                members.append((name, member, "constant"))
    return members


def _format_class(name: str, cls: type, display_name: str = "") -> List[str]:
    out: List[str] = [f"### {display_name or name}", ""]
    bases = []
    for base in getattr(cls, "__bases__", ()):
        if base is object:
            continue
        bases.append(getattr(base, "__name__", repr(base)))
    kind = "class"
    if getattr(cls, "_is_protocol", False) or getattr(cls, "_is_runtime_protocol", False):
        kind = "protocol"
    if hasattr(cls, "__dataclass_fields__"):
        kind = "dataclass"
    out.append(f"**{kind}**" + (f" — base: {', '.join(bases)}" if bases else ""))
    out.append("")
    out.append("```python")
    sig, params = _signature_params(cls)
    ret = _return_annotation(cls)
    out.append(f"class {name}{sig}" + (f" -> {ret}" if ret else ""))
    out.append("```")
    out.append("")

    fields = getattr(cls, "__dataclass_fields__", None)
    if fields:
        from dataclasses import MISSING

        rows = [
            "| Field | Type | Default |",
            "|---|---|---|",
        ]
        for field_name, field_obj in fields.items():
            default = ""
            if field_obj.default is not MISSING:
                default = repr(field_obj.default)
            elif field_obj.default_factory is not MISSING:
                default = "default_factory=" + repr(field_obj.default_factory)
            rows.append(
                "| `%s` | %s | %s |"
                % (_cell(field_name), _cell(_annotation(field_obj.type)), _cell(default))
            )
        out.extend(rows)
        out.append("")
    elif params:
        out.extend(_params_table(params))

    doc = inspect.getdoc(cls)
    if doc and not doc.startswith(f"{name}("):
        doc_lines = _doc_block(cls)
        if doc_lines:
            out.extend(doc_lines)

    methods = _class_methods(cls)
    # Separate constants from callables for compact display.
    callables = [(n, m, k) for n, m, k in methods if k != "constant"]
    constants = [(n, m) for n, m, k in methods if k == "constant"]
    for method_name, member, kind in callables:
        if method_name == "__init__":
            continue
        if kind == "property":
            out.append(f"#### {method_name} `property`")
            out.append("")
            doc = _doc_block(member)
            if doc:
                out.extend(doc)
            continue
        out.append(f"#### {method_name} ({kind})")
        out.append("")
        sig, params = _signature_params(member)
        ret = _return_annotation(member)
        out.append("```python")
        out.append(f"def {method_name}{sig}" + (f" -> {ret}" if ret else ""))
        out.append("```")
        out.append("")
        out.extend(_params_table(params))
        doc = _doc_block(member)
        if doc:
            out.extend(doc)
    if constants:
        out.append("#### Attributes")
        out.append("")
        out.append("| Attribute | Value |")
        out.append("|---|---|")
        for cname, value in constants:
            rep = repr(value)
            if len(rep) > MAX_CONST_REPR:
                rep = rep[:MAX_CONST_REPR] + "…"
            out.append(f"| `{cname}` | `{_cell(rep)}` |")
        out.append("")
    return out


def _public_names(module: types.ModuleType) -> List[Tuple[str, Any, str]]:
    if hasattr(module, "__all__"):
        names = list(module.__all__)
    else:
        names = []
        for n, obj in vars(module).items():
            if n.startswith("_"):
                continue
            if inspect.isfunction(obj) or inspect.isclass(obj):
                if getattr(obj, "__module__", None) == module.__name__:
                    names.append(n)
            elif isinstance(obj, (int, float, str, bool, tuple, list, dict, set)):
                if n.isupper():
                    names.append(n)
    out: List[Tuple[str, Any, str]] = []
    for n in sorted(dict.fromkeys(names), key=lambda x: (x.lower(), x)):
        try:
            obj = getattr(module, n)
        except Exception:
            continue
        if inspect.isclass(obj):
            kind = "class"
        elif inspect.iscoroutinefunction(obj):
            kind = "coroutine"
        elif inspect.isfunction(obj) or callable(obj) and not isinstance(obj, type) and not isinstance(obj, types.ModuleType):
            kind = "function"
        elif isinstance(obj, types.ModuleType):
            continue
        else:
            kind = "constant"
        out.append((n, obj, kind))
    return out


def _module_list() -> List[Tuple[str, types.ModuleType]]:
    specs: List[Tuple[str, str]] = []
    for info in sorted(pkgutil.iter_modules(circuitflow.__path__), key=lambda m: m.name):
        if info.name.startswith("_") or info.name in SKIP_MODULES:
            continue
        specs.append((f"circuitflow.{info.name}", info.name))
    # Extra public submodules that carry runtime APIs docs reference directly.
    extras = [
        ("circuitflow.core.runner", "circuitflow.core.runner"),
        ("circuitflow.models.registry", "circuitflow.models.registry"),
        ("circuitflow.models.base", "circuitflow.models.base"),
        ("circuitflow.harness.api", "circuitflow.harness.api"),
        ("circuitflow.harness.session", "circuitflow.harness.session"),
    ]
    seen = {s for s, _ in specs}
    for full, label in extras:
        if full not in seen:
            specs.append((full, label))
    modules = []
    for full, _label in specs:
        try:
            mod = importlib.import_module(full)
        except Exception as exc:  # pragma: no cover - defensive
            print(f"warning: skipping {full}: {exc}", file=sys.stderr)
            continue
        if mod is not None:
            modules.append((full, mod))
    return modules


def _module_section(full_name: str, module: types.ModuleType,
                    qualify: Optional[set] = None) -> List[str]:
    out: List[str] = [f"## {full_name}", ""]
    mod_doc = inspect.getdoc(module)
    if mod_doc:
        out.extend(_doc_block(module))
    entries = _public_names(module)
    if not entries:
        out.extend(["_No public objects in this module._", ""])
        return out
    funcs = [(n, o, k) for n, o, k in entries if k != "class" and k != "constant"]
    classes = [(n, o, k) for n, o, k in entries if k == "class"]
    constants = [(n, o, k) for n, o, k in entries if k == "constant"]
    qualify = qualify or set()

    def heading(name: str, kind: str) -> str:
        return f"{name} ({full_name}, {kind})" if name in qualify else name

    for name, obj, kind in classes:
        out.extend(_format_class(name, obj, heading(name, kind)))
    for name, obj, kind in funcs:
        if kind == "function" or kind == "coroutine":
            out.extend(_format_function(name, obj, heading(name, kind)))
        else:
            out.append(f"### {heading(name, kind)}")
            out.append("")
            out.append("```python")
            try:
                out.append(f"{name} = " + repr(obj)[:MAX_CONST_REPR])
            except Exception:
                out.append(f"{name} = <{type(obj).__name__}>")
            out.append("```")
            out.append("")
    if constants:
        constants_heading = f"Constants ({full_name})" if "Constants" in qualify else "Constants"
        out.extend([f"### {constants_heading}", "", "| Name | Value |", "|---|---|"])
        for name, obj, _kind in constants:
            rep = repr(obj)
            if len(rep) > MAX_CONST_REPR:
                rep = rep[:MAX_CONST_REPR] + "…"
            out.append(f"| `{name}` | `{_cell(rep)}` |")
        out.append("")
    return out


CORE_MODULES = {
    "circuitflow", "circuitflow.agent", "circuitflow.flow", "circuitflow.harness",
    "circuitflow.harness.api", "circuitflow.harness.session", "circuitflow.factory",
    "circuitflow.stations", "circuitflow.procs", "circuitflow.tools",
    "circuitflow.skills", "circuitflow.schema", "circuitflow.graphrunner",
    "circuitflow.adk", "circuitflow.beeai", "circuitflow.crewai",
    "circuitflow.langgraph", "circuitflow.llama", "circuitflow.maf",
    "circuitflow.openai_agents", "circuitflow.strands", "circuitflow.nodefns",
}
MODELS_MODULES = {
    "circuitflow.models", "circuitflow.models.base", "circuitflow.models.registry",
    "circuitflow.state",
    "circuitflow.knowledge", "circuitflow.stores", "circuitflow.websearch",
    "circuitflow.plugin", "circuitflow.database", "circuitflow.imgops",
    "circuitflow.pdf", "circuitflow.tovec", "circuitflow.vision",
    "circuitflow.voice", "circuitflow.notify", "circuitflow.report",
}
EVALS_MODULES = {"circuitflow.evalkit", "circuitflow.guardrails"}
CATEGORIES = [
    ("core", "core", "API Reference — Core", "Agents, harnesses, flows, factories, tools, procedures, dialects"),
    ("models", "models", "API Reference — Models", "Model bindings/clients, state ledger/pricing, knowledge stores, node functions, media and output helpers"),
    ("evals", "evals", "API Reference — Evals", "Evaluation kit, judges, reports, safety helpers and guardrails"),
    ("runtime", "runtime", "API Reference — Runtime", "Telemetry, run records, boards, serving, scheduling, jobs, sandboxing, cloud/fleet and utilities"),
]
def category_for(name: str) -> str:
    if name in CORE_MODULES:
        return "core"
    if name in MODELS_MODULES:
        return "models"
    if name in EVALS_MODULES:
        return "evals"
    return "runtime"

def build() -> Dict[str, str]:
    modules = [(full, mod, _public_names(mod)) for full, mod in _module_list()]
    by_cat: Dict[str, List[Tuple[str, types.ModuleType, List[Tuple[str, Any, str]]]]] = {
        slug_: [] for slug_, _label, _title, _desc in CATEGORIES
    }
    for full, mod, entries in modules:
        by_cat[category_for(full)].append((full, mod, entries))
        if full == "circuitflow":
            # Root package section is included in the Core page; keep the index clean.
            pass

    pages: Dict[str, str] = {}
    # Index page
    idx: List[str] = [
        "# API Reference",
        "",
        "Complete reference for CircuitFlow's public Python API, generated from the",
        "package source and docstrings by `scripts/build_api_reference.py`.",
        "Start with the task-oriented guides for explanations and runnable examples;",
        "use these pages for exact names, signatures, parameters, return annotations",
        "and docstrings.",
        "",
        "The reference is split by area:",
        "",
        "| Area | What it covers |",
        "|---|---|",
    ]
    for slug_, _label, title, desc in CATEGORIES:
        idx.append(f"| [{title}](api-{slug_}.md) | {desc} |")
    idx.extend([
        "",
        "## Top-level package",
        "",
        "`import circuitflow` / `from circuitflow import ...` exposes the primary",
        "decorators and runtime objects below. Each links to its defining module and",
        "full signature in the detail pages.",
        "",
        "| Name | Kind | Module |",
        "|---|---|---|",
    ])
    module_page: Dict[str, str] = {}
    for slug_, _label, _title, _desc in CATEGORIES:
        for full, _mod, _entries in by_cat[slug_]:
            module_page[full] = f"api-{slug_}.md"
    for n in getattr(circuitflow, "__all__", []):
        obj = getattr(circuitflow, n, None)
        if obj is None:
            continue
        if isinstance(obj, types.ModuleType):
            kind = "module"
            target = module_page.get(obj.__name__, "api-core.md")
            mod_link = f"[{obj.__name__}]({target}#{slug(obj.__name__)})"
        else:
            defining = getattr(obj, "__module__", None) or "circuitflow"
            if defining == "circuitflow":
                mod_link = "[circuitflow](#top-level-package)"
            else:
                target = module_page.get(defining, "api-core.md")
                mod_link = f"[{defining}]({target}#{slug(defining)})"
            if inspect.isclass(obj):
                kind = "class"
            elif inspect.isfunction(obj):
                kind = "function"
            else:
                kind = type(obj).__name__
        idx.append(f"| `{n}` | {kind} | {mod_link} |")
    idx.extend([
        "",
        "## Configuration and environment",
        "",
        "Runtime configuration is plain data (`CONFIG` in a module/CONFIG binding) and",
        "environment variables (credentials are never stored in code). Key references:",
        "",
        "- **Models and credentials:** [Models](models.md) — provider/model/effort/",
        "  `base_url`/`key`/`timeout`/`window`/`budget_tokens`/`fallback` bindings and",
        "  conventional environment variable names.",
        '- **Knowledge stores:** [Knowledge](knowledge.md) — `CONFIG["stores"]` engines.',
        '- **Web search:** [Models](models.md#web-search) — `CONFIG["search"]` and',
        "  `CIRCUITFLOW_SEARCH_*` variables.",
        "- **HTTP/retries:** [In production](enterprise.md#reliability-kwargs) — call-site",
        '  `retries`/`timeout`/`idempotency_key` and `CONFIG["http"]`.',
        "- **Runtime environment:** [In production](enterprise.md) and the per-page",
        "  references (`CIRCUITFLOW_RUN_DB`, `CIRCUITFLOW_LOG`, `CIRCUITFLOW_OTEL`,",
        "  `CIRCUITFLOW_BOARD_*`, `JIRA_*`, `GH_TOKEN`, ...).",
        "- **Telemetry:** [Observability](observability.md) — `configure_telemetry` options",
        "  and `CIRCUITFLOW_OTEL` / `OTEL_*` environment variables.",
        "",
        "## Stability",
        "",
        "After 1.0 growth is additive-only: new names, keyword-only parameters with",
        "defaults, new `CONFIG` keys and protocol implementations; no breaking",
        "signature changes outside a major version; deprecations warn one minor",
        "release before removal; dialect bridges are compatibility-tested per release.",
        "Per-release changes are listed in `CHANGELOG.md` at the repository root.",
        "",
        "Generated by `scripts/build_api_reference.py`; re-run it when public",
        "signatures or docstrings change.",
        "",
    ])
    pages["api.md"] = "\n".join(idx)

    for slug_, _label, title, desc in CATEGORIES:
        lines: List[str] = [
            f"# {title}",
            "",
            f"{desc}. Part of the [API Reference](api.md).",
            "",
        ]
        entries = by_cat[slug_]
        # API pages combine several modules. A symbol name (or the per-module
        # "Constants" table) repeated on one page would otherwise render two
        # headings with the same anchor, sending deep links to the wrong
        # section; qualify only the colliding headings with their module.
        def heading_slug(heading: str) -> str:
            value = re.sub(r"[^\w\s-]", "", heading.lower()).strip()
            return re.sub(r"\s+", "-", value)

        heading_counts: Dict[str, int] = {}
        for full, _mod, public in entries:
            if full == "circuitflow" or not public:
                continue
            for n, _obj, kind in public:
                if kind != "constant":
                    key = heading_slug(n)
                    heading_counts[key] = heading_counts.get(key, 0) + 1
            if any(kind == "constant" for _n, _obj, kind in public):
                key = heading_slug("Constants")
                heading_counts[key] = heading_counts.get(key, 0) + 1
        # Qualify by the rendered slug, not the raw name: `Factory` and
        # `factory` (or `circuitflow.harness.session` vs `Session`) collide
        # once GitHub slugs lowercase and strip punctuation.
        qualify = {name for name, count in
                   [(n, heading_counts.get(heading_slug(n), 0))
                    for full, _mod, public in entries
                    if full != "circuitflow" and public
                    for n, _obj, kind in public if kind != "constant"] +
                   [("Constants", heading_counts.get(heading_slug("Constants"), 0))]
                   if count > 1}
        for full, mod, public in entries:
            # Root package is documented via the top-level table on api.md.
            if full == "circuitflow":
                continue
            if not public:
                continue
            lines.extend(_module_section(full, mod, qualify))
            lines.extend(["---", ""])
        tail = [
            "Generated by `scripts/build_api_reference.py`; re-run it when public",
            "signatures or docstrings change.",
            "",
        ]
        pages[f"api-{slug_}.md"] = "\n".join(lines + tail)
    return pages


def main() -> int:
    pages = build()
    for name, out in pages.items():
        target = ROOT / "docs" / name
        target.write_text(out, encoding="utf-8")
        print(f"wrote {target.relative_to(ROOT)} ({len(out):,} chars, {out.count(chr(10)) + 1} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
