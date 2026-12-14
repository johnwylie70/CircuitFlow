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

Built in:

- **`MemoryStore`** — documents in memory, keyword scored. Zero dependencies,
  honest about not being a vector index; good for a handful of policies,
  examples and tests.
- **`HttpStore`** — POST `{"query": ..., "top_k": ...}` to a URL and read back
  `[{"text", "source", "score"}]` (or `{"results": [...]}`). This is the bridge
  to any self-hosted RAG gateway.

A real vector database plugs in behind the same interface:

```python
from circuitflow import register_engine

def chroma(name, entry):
    import chromadb
    client = chromadb.PersistentClient(path=entry["path"])
    collection = client.get_collection(entry["collection"])

    class ChromaStore:
        name = name
        description = entry.get("description", "")
        def search(self, query, top_k=5):
            result = collection.query(query_texts=[query], n_results=top_k)
            return [Chunk(text=text, source=meta.get("source", ""), score=score)
                    for text, meta, score in zip(result["documents"][0],
                                                 result["metadatas"][0],
                                                 result["distances"][0])]

    return ChromaStore()

register_engine("chroma", chroma)
```

The extra carries `chromadb`; the core stays standard-library, and the file
names the engine rather than an SDK.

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
