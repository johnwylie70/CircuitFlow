# Knowledge

> [Docs](README.md) · [Tutorial](tutorial.md) · [API](api.md) · [Models](models.md) · [Agents](agents.md) · [Harness](harness.md) · [Knowledge](knowledge.md) · [Procedures](procedures.md) · [Flows](flows.md) · [Factory](factory.md) · [Board](board.md) · [Issues](issues.md)


Wiring a store to an agent gives it three things, the same way the canvas does:

1. the store is **announced** — name and description in a short "available
   knowledge" block;
2. a **`search_<store>` tool**, for models that can call tools;
3. the **top passages pre-fetched** for models that cannot (on-device and CLI
   models), because they have no other way to ask.

```python
@agent(model="default", knowledge=["Product FAQ"])
def answer(ticket: dict) -> str:
    'Answer from the shop knowledge. Quote policies exactly.'
```

```python
CONFIG = {
    "stores": {
        "Product FAQ": {
            "engine": "http",
            "url": "https://rag.internal/search",
            "description": "Returns, delivery times and sizing.",
        }
    }
}
```

The name is the store's display name; the tool becomes `search_product_faq`.
Several stores can be attached — one tool each, and the descriptions are what
the model uses to choose.

## The store contract

A store is anything with a name, a description and a search:

```python
class Store:
    name: str
    description: str
    def search(self, query: str, top_k: int = 5) -> list[Chunk]: ...
```

`Chunk` is `text`, `source`, `score`.

Built in (core, no extra):

- **`MemoryStore`** — documents in memory, keyword scored. Zero dependencies,
  honest about not being a vector index; good for a handful of policies,
  examples and tests.
- **`HttpStore`** — POST `{"query": ..., "top_k": ...}` to a URL and read back
  `[{"text", "source", "score"}]` (or `{"results": [...]}`). This is the bridge
  to any self-hosted RAG gateway.

## Vector engines you can plug in

Three real vector backends ship behind the same interface — register
them once, then name the engine in CONFIG like any other store:

```python
from circuitflow.stores import register_engines

register_engines()   # chroma, qdrant, pgvector now resolve as engine="…"
```

| `engine=` | Extra | Point it at | Embeddings |
|---|---|---|---|
| `"chroma"` | `circuitflow[stores]` | `path=` (default `.circuitflow/stores/<name>`) | Chroma's default model, downloads once |
| `"qdrant"` | `circuitflow[qdrant]` | `url=` your server, or `path=` local file | Yours: pre-vectorized documents or an `embed=` callable |
| `"pgvector"` | `circuitflow[pgvector]` | `dsn=` your Postgres (vector extension) | Yours, same as qdrant |

```python
CONFIG = {"stores": {
    "Product FAQ": {"engine": "pgvector",
                    "dsn": "postgresql://kb@db.internal/kb",
                    "documents": [(text, vector), ...],   # or strings + embed=
                    "description": "Returns, delivery times and sizing."},
}}
```

Constructing one directly in code is the same objects:
`chroma_store(...)`, `qdrant_store(...)`, `pgvector_store(...)` from
`circuitflow.stores` — see [Node functions](nodes.md).

**Test locally, plug in your real store.** Nothing about the agent or
its `search_<store>` tool changes when the engine does — the name in
CONFIG is the whole swap. The comfortable path is: develop against
`memory` with the documents right in CONFIG (or a local `chroma`
path), get the flow right, then change the one `engine=` line (and its
connection keys) to your production qdrant/pgvector/http endpoint. If
your editor exports alongside the flow file — Studio's briefs folder
is the natural home for this — keep the test corpus there and point
the local engine at it while testing; the production engine replaces
it without touching flow code.

Any other vector database plugs in behind the same interface — a
factory function is the whole contract:

```python
from circuitflow import register_engine

def my_engine(name, entry):
    import myvectordb
    collection = myvectordb.connect(entry["dsn"]).collection(entry["collection"])

    class MyStore:
        name = name
        description = entry.get("description", "")
        def search(self, query, top_k=5):
            return [Chunk(text=hit.text, source=hit.source, score=hit.score)
                    for hit in collection.search(query, top_k)]

    return MyStore()

register_engine("mine", my_engine)   # CONFIG: {"engine": "mine", …}
```

The core stays standard-library, and the file names the engine rather
than an SDK.

## Query and Top-K

The canvas store node has a Query and a Top-K; `Knowledge` carries the same
settings:

```python
from circuitflow import Knowledge

@agent(model="default", knowledge=[
    Knowledge(store, top_k=3, query="input.value.question"),
])
def answer(ticket: dict) -> str: ...
```

- `query=None` (default) uses the input's `question`, `query` or `text` field,
  otherwise the input itself.
- A string can be a path (`input.value.question`), a template (`{{input}}`), or
  a fixed query.
- A callable receives the input and returns the query.

## Prefetch

By default, passages are pre-fetched only for models without tool calling.
Force or refuse it per attachment:

```python
Knowledge(store, prefetch=True)   # always send the passages
Knowledge(store, prefetch=False)  # never; the model must use the tool
```

## Example: a store an agent searches

The attached-store shape, whole: name the store in CONFIG, attach it,
the agent gets one search tool named after it.

```python
CONFIG = {
    "stores": {
        "Product FAQ": {"engine": "memory", "documents": [
            "Returns: 30 days, free postage, refund to the original card.",
            "Delivery: orders before 2pm ship the same day.",
        ], "description": "Returns, delivery times and sizing."},
    },
}


@agent(model="default", knowledge=["Product FAQ"])
def answer(ticket: dict) -> str:
    'Answer from the shop knowledge. Quote policies exactly.'
```

A real deployment swaps that `memory` engine for `http` (your search
service), `chroma` (`circuitflow[stores]`, embeds for you), `qdrant`
(`circuitflow[qdrant]`) or `pgvector` (`circuitflow[pgvector]`, both
take pre-vectorized documents or an `embed=` callable), or your own
engine via `register_engine` — the agent and the tool
(`search_product_faq`) do not change. See [Models](models.md) for bindings and [Node functions](nodes.md)
for calling a store as a step (`vectorstore.search(...)`).

## Pipeline shape

A store can also be an ordinary step, feeding an agent as data — the canvas's
pipeline mode:

```python
knowledge = search_product_faq(ticket["question"])
reply = write_reply({**ticket, "knowledge": knowledge})
```

That works on any model, tool-capable or not, and is the shape to reach for
when the query needs rewriting before the search.
