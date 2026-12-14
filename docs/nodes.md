# Node functions

A workflow drawn in Circuitry Studio exports to working Python, and
the processing nodes on that canvas — call an API, read a folder,
pause for a person, OCR a scan, resize an image — need real functions
behind them in the exported code. Those functions live in this
library, one family per kind of node. This page is the list, with how
to call each one. (How to run a flow afterwards is the [CLI](cli.md);
what the editor does with the same file is Studio's business.)

Most nodes need no library at all — a code node is a function, a
branch is an `if`, a loop is a `for`, a sqlite database is inline
`sqlite3` — and the exported file reads like Python written by hand:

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

The `# node:` comments tie each block of code back to its canvas
node, so the diagram and the file stay in step when either is edited.
Without Studio they are just comments.

## Everyday processing

Standard library only — `pip install circuitflow` covers all of it.

| Node | Python |
|---|---|
| HTTP / Action | `http.post(url, method="POST", body=...)`, plus `get`/`put`/`patch`/`delete`/`request(...)` and `http.configure(CONFIG)` defaults — JSON responses parse; HTTP errors return `{"error", "status", "data"}` instead of raising |
| Fork / Join | `gather(branch_a(input), branch_b(input))` — collects branch results, in order |
| Wait | `wait.seconds(n)` / `wait.until(iso)` |
| File | `file.read(path)` / `file.write(path, data)` |
| Files | `files.iterate(dir)` / `files.collect(dir, items)` |
| Save | `save.files(dest, items)` — tabular data saves as one CSV |
| Confirmation / Choice / Form / Message / File Upload | `ui.confirm()`, `ui.choice([...])`, `ui.form([...])`, `ui.message(...)`, `ui.file()` |
| Vector Store (as a step) | `vectorstore.search(store, query=..., top_k=...)` — `register(name, store)` / `configure(CONFIG)` / `get(name)` |
| MCP | `mcp.tools(server_id, filter=[...])` — servers via `register_server(id, command=[...])` or `configure(CONFIG)`, `close_all()` to stop them |
| Trigger (schedule) | `@schedule(cron="30 9 * * *")`, `@schedule(every=60)`, `@schedule(daily="09:30")`; `next_run(spec_or_fn)` says when one fires next |
| (anywhere) | `env("API_KEY")` |

```python
# HTTP, with production call-site behaviour (see In production):
reply = http.post(url, method="POST", body=payload,
                  retries=3, timeout=10, idempotency_key="ticket-7-notify")

# Pauses for a person (headless runs auto-decide instead of blocking):
approved = ui.confirm("Page the on-call?")
level = ui.choice(["Escalate", "Archive"], "Next step")

# Files in, files out:
docs = files.iterate("inbox")                    # [{path, name, size, ...}]
rows = [summarise(d) for d in docs]
saved = save.files("out", rows)                  # -> out/dataset.csv

# A named store, called as a step:
found = vectorstore.search("kb-store-1", query=ticket["title"], top_k=3)

# Tools from an MCP server, straight into an agent's tool list:
tools = mcp.tools("support-tools", filter=["create_issue", "search_docs"])
```

Two things worth knowing. `wait.seconds(n)` returns the seconds slept
unless you pass a value to pass through: `wait.seconds(n, value)`. And
`gather(...)` collects results that were already computed — it is the
join, not a scheduler.

## Special processing: OCR, images, documents, integrations

Heavier work lives in its own module behind one pip extra each.
Nothing is imported until its function is called, and calling one
without its extra fails naming the exact
`pip install circuitflow[...]` — `import circuitflow` itself stays
standard-library-only.

| Node | Module | Extra | What it does |
|---|---|---|---|
| Image Ops | `imgops` | `[images]` | `resize`/`rotate`/`flip`/`crop`/`convert`/`strip_metadata`/`watermark`/`layers`/`favicon_set`/`app_icon_set` (Pillow); `canny`/`edge_detect`/`threshold`/`find_contours`/`detect_shapes` (OpenCV, numpy fallback) |
| Database (non-sqlite) | `database` | `[db]` | `database.query(sql, params, engine=..., dsn=...)` / `execute(...)` via SQLAlchemy; sqlite works stdlib-only |
| Send Message | `notify` | — (stdlib) | `notify.send(text, channel="slack"\|"discord"\|"teams"\|"telegram"\|"email", ...)`; credentials from the environment |
| Vision (OCR, remove-background) | `vision` | `[vision]` | RapidOCR + snipbg (pip-only); pytesseract/rembg fall back when present |
| To Vector | `tovec` | `[tovec]` | raster → SVG via vtracer |
| PDF | `pdf` | `[docs]` | `pdf.render(html)` → PDF bytes via weasyprint |
| Integration (API endpoint) | `plugin` | — (stdlib) | `load_plugin(manifest, …)` → `Plugin`: connect a service by its OpenAPI description; its operations become callables and agent Tools (below) |
| Webhook serve | `serve` | `[serve]` FastAPI, `[flask]`, `[django]`, `[starlette]` (Lambda/stdlib: none) | `build_app`/`webhook_app`/`serve` (FastAPI), `flask_app`/`serve_flask`, `django_view`/`django_urls`, `starlette_app`, `lambda_handler` (no extra), `stdlib_handler`/`serve_stdlib` (no extra) — every dialect, one contract: POST JSON in, flow result out (see [In production](enterprise.md#deploying-apis-and-workers)) |
| Report | `report` | — (core) | `report(data, model=..., template="executive-summary")` — one model call; returns the document plus `outputExt`/mime hints so `save.files` names it |
| Vector stores (real backend) | `stores` | `[stores]` | Chroma behind the knowledge `search()` protocol: `chroma_store(name, documents, path)` (a `ChromaStore`) in code, or `register_engines()` + `CONFIG["stores"]` with `engine="chroma"` |
| Chat | `chat` | — (core) | `chat(msg, history=[...], model=..., system=...)` — the canvas output modes (`response` / `fullHistory`); `ChatSession` holds the conversation |

```python
from circuitflow import imgops, notify, pdf, vision

# OCR a scanned page: text plus per-line confidence and boxes.
page = vision.ocr(image_bytes)
text = page["text"]

# Cut the subject out of a photo (PNG bytes back).
cutout = vision.remove_background(image_bytes)

# Everyday image work, and detection:
small = imgops.resize(image_bytes, width=800)
shapes = imgops.find_contours(image_bytes)      # polygons, areas, kinds

# A document, and a message:
pdf_bytes = pdf.render("<h1>Invoice 7</h1><p>…</p>")
notify.send("Import finished: %d rows" % len(rows), channel="slack")
```

```python
from circuitflow.plugin import load_plugin

# Integration: describe the API once (its OpenAPI manifest), then call
# its operations like ordinary functions — in a flow, or as agent tools.
api = load_plugin("acme-openapi.json", token_env="ACME_API_KEY")
issue = api.get_issue(issue_id=42)
ticket = api.create_issue(title="…", labels=["auto"])

@agent(model="fast", tools=api.tools)
def support(ticket: dict) -> str:
    'Use the Acme operations to look the issue up and answer.'
```

```python
from circuitflow import chat, database, report, schedule, tovec, wait
from circuitflow.stores import chroma_store

# Wait for a timer or a moment (pass the value through, canvas-style):
wait.seconds(300, ticket)
wait.until("2026-12-14T09:30:00Z", ticket)

# On a timer (the schedule runner fires these — see In production):
@schedule(cron="30 9 * * *")
def morning_digest():
    ...

# A non-sqlite database, parameterized, rows back as dicts:
rows = database.query("SELECT id, title FROM tickets WHERE status = :s",
                      {"s": "open"}, engine="postgres", dsn=dsn, retries=2)
database.execute("UPDATE tickets SET title = :t WHERE id = :i", {"t": t, "i": i},
                 engine="postgres", dsn=dsn)

# Raster drawing to SVG, a report from data, one chat turn:
svg = tovec.to_svg(png_bytes)
doc = report(rows, model="fast", template="executive-summary")
answer = chat("Summarise these tickets", history=[...], model="fast", output="response")

# A real vector backend, attached like any other store:
store = chroma_store("Product FAQ", documents=[...], path="kb/")
from circuitflow.serve import build_app   # or flask_app / django_view / lambda_handler / …
app = build_app({"/triage": triage_flow})  # POST JSON in, flow result out
```

```bash
pip install circuitflow[images]    # imgops
pip install circuitflow[vision]    # OCR + background removal
pip install circuitflow[db]        # database (SQLAlchemy)
pip install circuitflow[docs]      # pdf (weasyprint)
pip install circuitflow[tovec]     # raster -> SVG
pip install circuitflow[stores]    # Chroma
pip install circuitflow[serve]     # FastAPI webhook serving
```

Two platform notes. The vision extra needs an `onnxruntime` wheel for
your Python version — current for the common platforms; where there is
no wheel yet the call fails naming `circuitflow[vision]`. And
`imgops` detection uses OpenCV where installed, with a pure-numpy
fallback where it is not.

A few canvas nodes only *show* something — a chart, a web widget, a
3D view. In the editor they are presentation; there is nothing for a
standalone program to execute, so they have no node function.
Everything that *does* something has one, above.
