"""Build the HTML docs site in docs/ from the markdown pages.

The markdown files are the source (docs/README.md is the index); this
script renders each to a standalone HTML page with the same left TOC
sidebar as Circuitry's help, and writes docs/<page>.html next to them.
Run:  python3 scripts/build_docs.py   (needs pandoc on PATH)

Generated HTML is committed, so the docs read properly on GitHub Pages,
a static host, or straight from a file:// URL — no build step at view time.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"

# (slug, source md, title, group)
# Sidebar order is feature-first (owner, 2026-12-14): what you can build
# and run, in the order a team reaches for it — not the lib's internal
# component layout. Reference stays last.
PAGES = [
    ("index", "README.md", "Docs home", None),
    ("tutorial", "tutorial.md", "Tutorial: getting started", "Getting started"),
    ("examples", "examples.md", "Examples", "Getting started"),
    ("agent-lifecycle", "agent-lifecycle.md", "Taking an agent to production", "Getting started"),
    ("agents", "agents.md", "Agents", "Agents and workflows"),
    ("harness", "harness.md", "Harness", "Agents and workflows"),
    ("voice", "voice.md", "Voice", "Agents and workflows"),
    ("flows", "flows.md", "Flows", "Agents and workflows"),
    ("worktrees", "worktrees.md", "Worktrees", "Agents and workflows"),
    ("dialects", "dialects.md", "Framework dialects", "Agents and workflows"),
    ("procedures", "procedures.md", "Procedures", "Agents and workflows"),
    ("nodes", "nodes.md", "Node functions", "Agents and workflows"),
    ("services", "services.md", "Service connectors", "Agents and workflows"),
    ("custom-pipelines", "custom-pipelines.md", "Building your own pipeline", "Agents and workflows"),
    ("factory", "factory.md", "Factory", "Software factory"),
    ("board", "board.md", "The board", "Software factory"),
    ("journey", "journey.md", "The ticket's journey", "Software factory"),
    ("recipes", "recipes.md", "Recipes", "Software factory"),
    ("issues", "issues.md", "Jira and GitHub issues", "Software factory"),
    ("fleet-design", "fleet-design.md", "Fleet design & SDLC", "Software factory"),
    ("fleet", "fleet.md", "Fleet Manager", "Software factory"),
    ("improvement-loop", "improvement-loop.md", "The improvement loop", "MLOps"),
    ("mlops", "mlops.md", "MLOps coverage", "MLOps"),
    ("models", "models.md", "Models", "Models and knowledge"),
    ("knowledge", "knowledge.md", "Knowledge", "Models and knowledge"),
    ("evaluating-agents", "evaluating-agents.md", "Evaluating your agent", "Evaluation and observability"),
    ("judges", "judges.md", "Judges", "Evaluation and observability"),
    ("evals", "evals.md", "Evals", "Evaluation and observability"),
    ("checking-agent-safety", "checking-agent-safety.md", "Checking your agent is safe", "Evaluation and observability"),
    ("safety-evals", "safety-evals.md", "Safety Evals", "Evaluation and observability"),
    ("monitoring-agents", "monitoring-agents.md", "Monitoring your first agent", "Evaluation and observability"),
    ("observability", "observability.md", "Observability", "Evaluation and observability"),
    ("integrations", "integrations.md", "Integrations", "Evaluation and observability"),
    ("fine-tuning", "fine-tuning.md", "Fine-tuning a model", "Fine-tuning"),
    ("hf-to-browser", "hf-to-browser-guide.md", "Hugging Face to browser chat", "Fine-tuning"),
    ("training-data", "training-data.md", "Training data", "Fine-tuning"),
    ("portable-models", "portable-models.md", "Portable models", "Fine-tuning"),
    ("enterprise", "enterprise.md", "In production", "In production"),
    ("runs", "runs.md", "Durable runs", "In production"),
    ("scheduling", "scheduling.md", "Schedules & jobs", "In production"),
    ("queues", "queues.md", "Queues & workers", "In production"),
    ("gates", "gates.md", "Gates", "In production"),
    ("budget", "budget.md", "Budgets", "In production"),
    ("serving", "serving.md", "Serving APIs & workers", "In production"),
    ("deploy", "deploy.md", "Deploying", "In production"),
    ("logging", "logging.md", "Logging", "In production"),
    ("debugging", "debugging.md", "Debugging", "In production"),
    ("guardrails", "guardrails.md", "Guardrails", "Safety and governance"),
    ("safety", "safety.md", "Safety and governance", "Safety and governance"),
    ("sandbox", "sandbox.md", "Sandboxing", "Safety and governance"),
    ("api", "api.md", "API Reference", "Reference"),
    ("api-core", "api-core.md", "Core API", "Reference"),
    ("api-models", "api-models.md", "Models API", "Reference"),
    ("api-evals", "api-evals.md", "Evals API", "Reference"),
    ("api-runtime", "api-runtime.md", "Runtime API", "Reference"),
    ("cli", "cli.md", "CLI reference", "Reference"),
    ("finetune-api", "finetune-api.md", "Fine-tune API", "Reference"),
    ("finetune-cli", "finetune-cli.md", "Fine-tune CLI", "Reference"),
    ("migration", "migration.md", "Coming from other frameworks", "Reference"),
    ("terminology", "terminology.md", "Terminology", "Reference"),
]

TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%%TITLE%% — CircuitFlow docs</title>
<link rel="icon" href="assets/logo-white.png">
<style>
*{box-sizing:border-box} html,body{height:100%}
html{background:#0c0c0e;overscroll-behavior-y:none}
body{margin:0;font-family:system-ui,sans-serif;background:#0c0c0e;color:#d4d4d8;overscroll-behavior-y:none}
aside{width:264px;border-right:1px solid #27272a;background:#101012;position:fixed;left:0;top:0;bottom:0;overflow-y:auto;padding:1rem .75rem;z-index:10}
.brand{display:flex;align-items:center;gap:6px;margin:.25rem .5rem 1rem;text-decoration:none}
.brand img{border-radius:4px}
.wordmark{font-weight:700;font-size:18px;line-height:28px;background:linear-gradient(90deg,#06b6d4,#c084fc);-webkit-background-clip:text;background-clip:text;color:transparent}
nav h3{font-size:10px;text-transform:uppercase;letter-spacing:.06em;color:#71717a;margin:1rem .5rem .35rem}
nav a{display:block;padding:.35rem .5rem;border-radius:6px;color:#a1a1aa;text-decoration:none;font-size:13px}
nav a:hover{background:#27272a;color:#e4e4e7}
nav a.on{background:rgba(144,170,228,.15);color:#90AAE4;font-weight:500}
main{margin-left:264px;padding:2rem 2.5rem;max-width:1164px}
main h1{font-size:1.7rem;color:#f4f4f5} main h2{color:#f4f4f5;border-bottom:1px solid #27272a;padding-bottom:.35rem;margin-top:2.2rem}
main h3{color:#e4e4e7} main a{color:#90AAE4} main p,main li{line-height:1.65;color:#c8c8cc}
main code{background:#27272a;border-radius:4px;padding:.1rem .35rem;font-size:.86em;color:#e4e4e7}
main pre{background:#141416;border:1px solid #27272a;border-radius:8px;padding:1rem;overflow-x:auto}
main pre code{background:none;padding:0;color:#e6edf3}
.sourceCode .kw,.sourceCode .cf,.sourceCode .im{color:#ff7b72;font-weight:600}
.sourceCode .st{color:#a5d6ff}
.sourceCode .co{color:#8b949e;font-style:italic}
.sourceCode .dv,.sourceCode .op,.sourceCode .on{color:#79c0ff}
.sourceCode .at,.sourceCode .bu{color:#ffa657}
.sourceCode .fu{color:#d2a8ff}
.sourceCode .va{color:#e6edf3}
.sourceCode .cn{color:#ffa657}
.sourceCode .er{color:#ff7b72}
main table{border-collapse:collapse;width:100%;margin:1rem 0}
main th,main td{border:1px solid #27272a;padding:.45rem .7rem;text-align:left;font-size:.92em}
main th{background:#18181b;color:#f4f4f5}
main img{max-width:100%;border-radius:8px;border:1px solid #27272a}
main blockquote{border-left:3px solid #3f3f46;margin-left:0;padding-left:1rem;color:#a1a1aa}
#tocbar{display:none}
#tocbtn{display:none;width:2.75rem;height:2.75rem;border-radius:9999px;border:0;background:#2563eb;color:#fff;align-items:center;justify-content:center;cursor:pointer;box-shadow:0 8px 24px rgba(0,0,0,.5);font-size:1.2rem}
#tooclose{display:none;position:fixed;top:.5rem;right:.75rem;z-index:30;border:0;background:none;color:#a1a1aa;font-size:1.25rem;cursor:pointer;padding:.5rem}
#tocbackdrop{display:none;position:fixed;inset:0;z-index:5;background:rgba(0,0,0,.5);backdrop-filter:blur(4px)}
aside.open ~ #tocbackdrop{display:block}
aside.open ~ #tooclose{display:block}
@media (max-width:760px){aside{width:20rem;transform:translateX(-100%);transition:transform .2s ease}aside.open{transform:translateX(0);box-shadow:0 0 40px rgba(0,0,0,.6)}main{margin-left:0;padding:1.25rem}#tocbar{display:block;padding:0.5rem 0.75rem 0}#tocbtn{display:inline-flex}}
</style>
</head>
<body>
<aside>
<a class="brand" href="index.html"><img src="assets/logo-white.png" width="22" height="22" alt="CircuitFlow logo"><span class="wordmark">CircuitFlow</span></a>
<nav>
%%SIDEBAR%%
</nav>
</aside>
<div id="tocbar"><button id="tocbtn" aria-label="Table of contents" onclick="document.querySelector('aside').classList.toggle('open')">&#9776;</button></div>
<main>
%%CONTENT%%
</main>
<button id="tooclose" aria-label="Close table of contents" onclick="document.querySelector('aside').classList.remove('open')">&#10005;</button>
<div id="tocbackdrop" onclick="document.querySelector('aside').classList.remove('open')"></div>
<script>document.querySelectorAll('aside a').forEach(function(a){a.addEventListener('click',function(){document.querySelector('aside').classList.remove('open')})});</script>
</body>
</html>
"""


def sidebar(current: str) -> str:
    parts: list[str] = []
    group: str | None = None
    for slug, _src, title, grp in PAGES:
        if grp != group:
            if grp:
                parts.append(f"<h3>{grp}</h3>")
            group = grp
        cls = ' class="on" aria-current="page"' if slug == current else ""
        parts.append(f'<a href="{slug}.html"{cls}>{title}</a>')
    return "\n".join(parts)


def main() -> int:
    client_src = ROOT / "clients" / "voice-client.js"
    if client_src.is_file():
        shutil.copyfile(client_src, DOCS / "voice-client.js")
        print("copied docs/voice-client.js from clients/")
    pandoc = shutil.which("pandoc")
    if not pandoc:
        print("pandoc not found on PATH — install it (https://pandoc.org) to build the docs", file=sys.stderr)
        return 1
    for slug, src_name, title, _grp in PAGES:
        src = DOCS / src_name
        if not src.is_file():
            print(f"missing {src} — skipping", file=sys.stderr)
            continue
        fragment = subprocess.run(
            [pandoc, "--from", "markdown", "--to", "html5", str(src)],
            capture_output=True, text=True, check=True,
        ).stdout
        # Cross-page markdown links point at the generated HTML siblings.
        fragment = fragment.replace('href="README.md"', 'href="index.html"')
        fragment = re.sub(r'href="([A-Za-z0-9_-]+)\.md(#|")', r'href="\1.html\2', fragment)
        # The index page is the TOC landing itself; demote its H1 use is harmless.
        html = (TEMPLATE
                .replace("%%TITLE%%", title)
                .replace("%%SIDEBAR%%", sidebar(slug))
                .replace("%%CONTENT%%", fragment))
        out = DOCS / f"{slug}.html"
        out.write_text(html, encoding="utf-8")
        print(f"built {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
