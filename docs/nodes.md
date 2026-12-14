# Node functions

Circuitry Studio is a visual editor for workflows: you draw the steps
on a canvas, and Studio writes the Python for you. That Python is
plain, readable Python — that is the point — and it is also the
program: you can run it, test it and deploy it without ever opening
the editor again. (You can write the same file by hand, too, and open
it in Studio to see the diagram. The file is the meeting point.)

Studio can generate the same workflow in a few shapes — plain
CircuitFlow Python (the default, shown here), or as LangGraph, CrewAI,
ADK and similar framework code when a project wants one of those
runtimes underneath. Whatever the shape, the canvas nodes have to turn
into something that runs. Most become ordinary Python, as a Python
developer would write them:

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

A code node is a function, a branch is an `if`, a loop is a `for`, a
Set Variable is just a local, a Database node on sqlite is inline
`sqlite3`, a Text or Sheet node is a literal. No library needed for
any of that.

The nodes that *do* something to the outside world — call an API,
read files, pause for a person, run OCR over a scan — cannot be
invented by generated code. They need a real function to call, and
that is what this library provides: the **node functions**, one family
per kind of canvas node. A generated file imports them by name —
`from circuitflow import flow, agent, http, gather, wait, file, files,
save, ui, vectorstore, mcp` — and because they are all standard
library, the file runs anywhere Python does.

Each `# node:` comment marks one canvas node. It is there so the code
and the diagram stay tied together: edit the canvas and Studio rewrites
the code below the comment; edit the code and Studio re-reads it. If
you never open Studio, the comments are just comments — Studio can
hide them for a clean read, and the file runs the same with or without
them.

The everyday families:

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

Two things worth knowing before you rely on them: `wait.seconds(n)` cannot pass
the canvas input through (the emitted call carries no value), so it
returns the seconds slept — pass `wait.seconds(n, value)` to get the
canvas behaviour. And `gather(...)` collects already-evaluated branch
results, so it cannot parallelise after the fact; the join's output is
the list, in branch order.

## Special nodes: OCR, images and other heavy lifting

Some canvas nodes do work a plain Python statement cannot: OCR over a
scanned document, resizing and detecting shapes in images, turning a
raster drawing into SVG, rendering a PDF. Studio can draw all of
those, and for the generated code to run on its own, the library
supplies the node function behind each one — in its own module, with
its own optional extra:

Nothing below is imported until its function is called. Using one
without its extra installed fails with an error naming the exact
`pip install circuitflow[...]` — the library never drags a backend in
for code paths you don't take, and `import circuitflow` stays
standard-library-only, so `pip install circuitflow` alone is enough
for everyday flows.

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

A few canvas nodes only *show* something — a chart, a web widget, a
3D view. In the editor they are presentation; there is nothing for a
standalone program to execute, so they deliberately have no node
function. Everything that *does* something has one.

## Installing the extras

`pip install circuitflow` gives you everything above the special
nodes, standard library only. Each heavier family is one extra, and
every extra is a normal wheel for your platform — macOS, Windows and
Linux all covered:

```bash
pip install circuitflow[images]    # Pillow + OpenCV for imgops
pip install circuitflow[vision]    # OCR + background removal (RapidOCR, snipbg)
pip install circuitflow[db]        # SQLAlchemy for non-sqlite engines
pip install circuitflow[docs]      # weasyprint for PDF rendering
pip install circuitflow[tovec]     # vtracer for raster -> SVG
pip install circuitflow[stores]    # Chroma vector store
pip install circuitflow[serve]     # FastAPI + uvicorn webhook serving
```

Two honest platform notes. The vision extra needs an `onnxruntime`
wheel for your Python version — current ones for the common platforms
and versions; on a Python with no wheel yet, the call fails naming
`circuitflow[vision]` rather than pretending. And image *detection*
ops (`imgops` contours/shapes) use OpenCV where it is installed and
fall back to a pure-numpy implementation where it is not, so they keep
working either way. Everything else is platform-independent Python.

## Example: folders in, summaries out

Node functions are for hand-written code too — nothing about them
needs the editor. Here is a complete batch program: read a folder,
summarise each file, write a CSV. (Open this same file in Circuitry
Studio and it draws as a diagram beside the code — that is an editor
feature; the program above needs nothing but the library.)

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

## Running a flow file

```bash
pip install circuitflow
circuitflow run triage.py --input '{"ticket_id": 7}'   # NDJSON node events
circuitflow graph triage.py                            # marked-callable inventory
python triage.py                                       # or just run it
```
