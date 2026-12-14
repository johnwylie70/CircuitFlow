# Node functions

What a generated file actually looks like — canvas nodes become plain
Python statements, with the family calls where the library is needed:

```python
@flow
def triage(input):
    # node: Fetch Tickets -> [db:sqlite]
    with sqlite3.connect(CONFIG["db"]["file"]) as conn:
        conn.row_factory = sqlite3.Row
        tickets = [dict(r) for r in conn.execute(
            "SELECT id, title FROM tickets WHERE status = 'open'").fetchall()]

    # node: Fan Out ->
    fan_out = gather(enrich_fn(input), knowledge_fn(input))

    # node: Approved? ->
    approved = ui.confirm()
    return fan_out
```

Most canvas nodes need no library at all. A code node is a function, a
branch is an `if`, a loop is a `for`, a Set Variable is a local, a
Database node on sqlite is inline `sqlite3`, a Text or Sheet node is a
literal. The generated file reads like Python a Python developer would
write, because Circuitry writes it that way on purpose.

Generated files carry one `# node:` comment per node. That line is not
decoration: it anchors the node's identity, span and edge handles, which
is what makes canvas↔code reversible near-exactly (the Studio preview
can hide the comments for a clean read; the file keeps them). And the
direction of travel is deliberate — everything an enterprise team would
ask of a workflow framework (durability, scheduling, observability,
deployment, governance) is built behind the runner and these calls,
never as ceremony in the generated file: the syntax stays the cleanest
of any dialect Circuitry emits (DESIGN §1, "the beauty moat").

The nodes that *do* need a runtime surface are the ones with side
effects or a pause in them. Those are the family names a generated file
imports — `from circuitflow import flow, agent, http, gather, wait,
file, files, save, ui, vectorstore, mcp` — and they are all standard
library, so a generated flow runs anywhere Python does:

| Canvas node | Python |
|---|---|
| HTTP / Action | `http.post(url, method="POST", body=...)` — JSON responses parse; HTTP errors return `{"error", "status", "data"}` instead of raising; `retries=`/`timeout=`/`idempotency_key=` for production call sites (see [In production](enterprise.md#reliability-kwargs)) |
| Fork / Join | `gather(branch_a(input), branch_b(input))` — collects branch results, in order |
| Wait | `wait.seconds(n)` / `wait.until(iso)` |
| File | `file.read(path)` / `file.write(path, data)` — write passes data through |
| Files | `files.iterate(dir)` (descriptors) / `files.collect(dir, items)` |
| Save | `save.files(dest, items)` — mirrors source names; tabular data saves as one CSV |
| Confirmation / Choice / Form / Message / File Upload | `ui.confirm()`, `ui.choice([...])`, `ui.form([...])`, `ui.message(...), ui.file()` — terminal prompts; headless runs auto-decide |
| Vector Store (as a step) | `vectorstore.search(store, query=..., top_k=...)` — stores register with `vectorstore.register(name, store)` or come from `CONFIG["stores"]` |
| MCP | `mcp.tools(server_id, filter=[...])` — real stdio MCP client; servers register with `mcp.register_server(id, command=[...])` |
| Trigger (schedule) | `@schedule(cron="30 9 * * *")`, `@schedule(every=60)`, `@schedule(daily="09:30")` |
| (anywhere) | `env("API_KEY")` — an environment variable, the Python spelling of `{{env.API_KEY}}` |

Two honest divergences to know about. `wait.seconds(n)` cannot pass
the canvas input through (the emitted call carries no value), so it
returns the seconds slept — pass `wait.seconds(n, value)` to get the
canvas behaviour. And `gather(...)` collects already-evaluated branch
results, so it cannot parallelise after the fact; the join's output is
the list, in branch order.

## Heavier nodes: one module and one extra each

Nothing below is imported until its function is called. Using one
without its extra installed fails with an error naming the exact
`pip install circuitflow[...]` — the library never drags a backend in
for code paths you don't take, and `import circuitflow` stays
standard-library-only.

| Canvas node | Module | Extra | What it does |
|---|---|---|---|
| Image Ops | `imgops` | `[images]` | resize/rotate/flip/crop/convert/strip-metadata/watermark/layers/icon sets (Pillow); canny/threshold/find-contours/detect-shapes (OpenCV, with a numpy fallback where OpenCV is absent) |
| Database (non-sqlite) | `database` | `[db]` | `database.query(sql, params, engine=..., dsn=...)` / `execute(...)` via SQLAlchemy; sqlite works stdlib-only |
| Send Message | `notify` | — (stdlib) | `notify.send(text, channel="slack"\|"discord"\|"teams"\|"telegram"\|"email", ...)`; credentials from the environment |
| Vision (OCR, remove-background) | `vision` | `[vision]` | RapidOCR + snipbg (onnxruntime, pip-only); pytesseract/rembg fall back when present |
| To Vector | `tovec` | `[tovec]` | raster → SVG via vtracer |
| PDF | `pdf` | `[docs]` | `pdf.render(html)` → PDF bytes via weasyprint |
| Webhook serve | `serve` | `[serve]` FastAPI, `[flask]`, `[django]`, `[starlette]` (Lambda/stdlib: none) | Every dialect, one contract — POST JSON in, flow result out: FastAPI `build_app(...)`, Flask `flask_app(...)`, Django `django_view(...)` + `django_urls(...)` for your project's urlconf, Starlette `starlette_app(...)`, Lambda `lambda_handler(routes)`, zero-dep `serve_stdlib(...)` |
| Report | `report` | — (core) | `report(data, model=..., template="executive-summary")` — one model call; returns the document plus `outputExt`/mime hints so `save.files` names it |
| Vector stores (real backend) | `stores` | `[stores]` | Chroma behind the knowledge `search()` protocol: `chroma_store(name, documents, path)` in code, or `register_engines()` + `CONFIG["stores"]` with `engine="chroma"` |
| Chat | `chat` | — (core) | `chat(msg, history=[...], model=..., system=...)` — the canvas output modes (`response` / `fullHistory`); `ChatSession` holds the conversation for you |
| Plugin | `plugin` | — (stdlib) | `load_plugin(manifest, base_url=..., token_env="...")` — OpenAPI operations as callables (`plugin.get_issue(...)`) and agent Tools (`plugin.tools`); manifest as dict, JSON string, path or URL |

Display-only canvas nodes (chart, web widgets, 3D, notes) have no
Python execution meaning and deliberately have no function here.

## Where each piece runs

| | Desktop pip | Pyodide (browser) | iOS bundled Python |
|---|---|---|---|
| Tier-1 families | ✓ | ✓ | ✓ |
| imgops Pillow ops | ✓ | ✓ (Pillow bundled) | ✓ (Pillow bundled) |
| imgops detect ops | ✓ | ✓ (OpenCV in Pyodide's catalog) | ✓ via numpy fallback |
| database (SQLAlchemy) | ✓ | ✓ (bundled) | ✗ — sqlite stdlib still works |
| vision (onnxruntime) | ✓ | ✗ named error | ✗ named error |

A named error on a runtime without the backend is a routing fact, not
a failure of the flow: the run resolver sends the step to a runtime
that can serve it (Pyodide, the device, or a connected computer).

## Example: folders in, summaries out

The classic batch pipeline, whole file — files node in, plain loop,
save node out:

```python
from circuitflow import file, files, save


def summarise(doc: dict) -> dict:
    words = len(file.read(doc["path"]).split())
    return {"file": doc["name"], "words": words}


def process(input: dict) -> dict:
    docs = files.iterate(input["folder"])          # descriptors, sorted
    rows = [summarise(d) for d in docs]             # a loop is a loop
    return save.files(input["out"], rows)           # tabular rows -> dataset.csv
```

```bash
circuitflow run process.py --input '{"folder": "inbox", "out": "out"}'
```

## Running a generated file

```bash
pip install circuitflow
circuitflow run triage.py --input '{"ticket_id": 7}'   # NDJSON node events
circuitflow graph triage.py                            # marked-callable inventory
python triage.py                                       # or just run it
```
