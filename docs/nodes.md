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
| MCP | Consume: `mcp.tools(server_id, filter=[...])` — local stdio servers via `register_server(id, command=[...])`, remote Streamable-HTTP via `register_server(id, url=…, token_env=…)` or CONFIG, `close_all()` to stop them. Create: `mcp.serve_stdio([fn, ...])` exposes your functions as a server |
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

# ...or expose your own functions as an MCP server (blocks; stdio):
# mcp.serve_stdio([lookup_order, refund])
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
standard-library-only. One entry per family:

### Vision — OCR and background removal (`vision`, `circuitflow[vision]`)

```python
from circuitflow import vision

page = vision.ocr(image_bytes)        # {"text": …, "lines": [{"text", "score", "box"}]}
cutout = vision.remove_background(image_bytes)   # subject cut out, PNG result back
```

RapidOCR + snipbg, pip-only; pytesseract/rembg are used instead when
they are installed. The first background-removal run downloads its
model once (~170 MB, cached).

### Image Ops (`imgops`, `circuitflow[images]`)

```python
from circuitflow import imgops

small = imgops.resize(image_bytes, width=800)
turned = imgops.rotate(image_bytes, 90)
clean = imgops.strip_metadata(image_bytes)
icons = imgops.favicon_set(image_bytes, prefix="icon-")

contours = imgops.find_contours(image_bytes)   # polygons, areas, kinds
shapes = imgops.detect_shapes(image_bytes)
edges = imgops.canny(image_bytes, low=50, high=150)
```

Also `flip`, `crop`, `convert`, `threshold`, `edge_detect`,
`watermark`, `layers`, `app_icon_set`. Pillow ops always; detection
ops use OpenCV where installed, pure numpy where not.

### Documents — PDF, vector graphics, reports (`pdf`, `tovec`, `report`)

```python
from circuitflow import pdf, report, tovec

pdf_bytes = pdf.render("<h1>Invoice 7</h1><p>…</p>")     # circuitflow[docs]
svg = tovec.to_svg(png_bytes)                            # circuitflow[tovec]
doc = report(rows, model="fast", template="executive-summary")
# doc: {"value": text, "name": "report.md", "outputExt", "outputMimeType"}
```

### Database beyond sqlite (`database`, `circuitflow[db]`)

```python
from circuitflow import database

rows = database.query("SELECT id, title FROM tickets WHERE status = :s",
                      {"s": "open"}, engine="postgres", dsn=dsn, retries=2)
database.execute("UPDATE tickets SET title = :t WHERE id = :i",
                 {"t": title, "i": ticket_id}, engine="postgres", dsn=dsn)
```

SQLAlchemy underneath, always parameterized; sqlite engines work
stdlib-only with no extra.

### Send Message (`notify`, standard library)

```python
from circuitflow import notify

notify.send("Import finished: %d rows" % len(rows), channel="slack")
notify.send("Deploy failed", channel="email", to="ops@example.com")
```

Channels: slack, discord, teams, telegram, email. Credentials come
from the environment (`SLACK_WEBHOOK_URL` and friends).

### Integration — an API endpoint (`plugin`, standard library)

Design the call in Studio, export it, and it lands as one integration
object described by the service's OpenAPI manifest:

```python
from circuitflow.plugin import load_plugin

api = load_plugin("acme-openapi.json", token_env="ACME_API_KEY")   # a Plugin
issue = api.get_issue(issue_id=42)                 # operations are callables
ticket = api.create_issue(title="…", labels=["auto"])
```

Hand the same operations to an agent as tools with `tools=api.tools`.
Every operation name comes from the manifest's `operationId`s.

### Vector stores with a real backend (`stores`, extras per engine)

```python
from circuitflow.stores import chroma_store, pgvector_store, qdrant_store, register_engines

store = chroma_store("Product FAQ", documents=[...], path="kb/")   # a ChromaStore: local, embeds for you
store = qdrant_store("Product FAQ", url="http://localhost:6333", embed=my_embedder)
store = pgvector_store("Product FAQ", dsn="postgresql://…/kb", embed=my_embedder)
found = store.search("returns", top_k=3)     # same Chunk shape from all three
```

Chroma (`circuitflow[stores]`) is the zero-infra default and embeds
for you; Qdrant (`circuitflow[qdrant]`, local file or your server) and
pgvector (`circuitflow[pgvector]`, your Postgres plus the vector
extension) take pre-vectorized documents or an `embed=` callable —
they store vectors, they don't make them. Or register all three once
with `register_engines()` and name the engine in CONFIG
(`engine="chroma"|"qdrant"|"pgvector"`) like any other store — which
is what generated code does. Any other vector database plugs in the
same way via `register_engine` (see [Knowledge](knowledge.md)).

### Webhook serving (`serve`)

```python
from circuitflow.serve import build_app        # FastAPI (circuitflow[serve])
# webhook_app = the one-flow form · serve() runs it under uvicorn
# Flask: flask_app / serve_flask · Django: django_view / django_urls
# Starlette: starlette_app · No extra: lambda_handler · stdlib_handler / serve_stdlib

app = build_app({"/triage": triage_flow}, token="…")   # or auth= your verifier
```

One contract in every dialect: POST JSON in, flow result out,
response-node shape honoured, 500 as `{"error": …}`. Details in
[In production](enterprise.md#deploying-apis-and-workers).

A few canvas nodes only *show* something — a chart, a web widget, a
3D view. In the editor they are presentation; there is nothing for a
standalone program to execute, so they have no node function.
Everything that *does* something has one, above.
