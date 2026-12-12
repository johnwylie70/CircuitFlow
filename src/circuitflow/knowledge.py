"""Knowledge attached to an agent: a store beside the flow, searched per run.

Wiring a store to an agent gives it three things, exactly as the canvas does:

1. the store is ANNOUNCED — name and description in a short "available
   knowledge" block, so the model knows what it can look up;
2. a `search_<store>` tool, when the model can call tools;
3. the top passages for the current input, when it cannot (on-device and CLI
   models), because they cannot ask for them.

The store itself is a role like any other: `search(query, top_k) -> chunks`.
`MemoryStore` and `HttpStore` cover the small and the gateway cases; a real
vector database (Chroma, Qdrant, pgvector, Pinecone) plugs in through
`register_engine`, so the extra carries its own dependency and the core stays
standard-library.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Protocol, Sequence, Tuple

from .models.base import CircuitFlowError, ProviderDown
from .tools import Tool


class StoreNotFound(CircuitFlowError):
    """A store named by an agent is not defined in CONFIG['stores']."""


@dataclass
class Chunk:
    """One passage returned by a store."""

    text: str
    source: str = ""
    score: float = 0.0


class Store(Protocol):
    name: str
    description: str

    def search(self, query: str, top_k: int = 5) -> List[Chunk]:
        ...


def slug(name: str) -> str:
    """`Product FAQ` -> `product_faq` (the tool is `search_product_faq`)."""
    cleaned = re.sub(r"[^a-z0-9]+", "_", (name or "").lower()).strip("_")
    return cleaned or "knowledge"


class MemoryStore:
    """A small store over documents already in memory — keyword scored.

    Not a vector index: it is the zero-dependency default, honest about being
    a keyword match, and useful for a handful of policy documents, tests and
    examples. Anything larger belongs to a vector database behind the same
    `search` interface.
    """

    def __init__(self, name: str, documents: Iterable[str], description: str = "") -> None:
        self.name = name
        self.description = description
        self.documents = [document for document in documents if document and document.strip()]

    def search(self, query: str, top_k: int = 5) -> List[Chunk]:
        terms = [word for word in re.findall(r"[a-z0-9]+", (query or "").lower()) if len(word) > 2]
        if not terms:
            return []
        scored: List[Tuple[float, Chunk]] = []
        for index, document in enumerate(self.documents):
            low = document.lower()
            hits = sum(low.count(term) for term in terms)
            if hits:
                scored.append((float(hits), Chunk(text=document.strip(), source="%s#%d" % (self.name, index + 1), score=float(hits))))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [chunk for _, chunk in scored[: max(1, top_k)]]


class HttpStore:
    """A search endpoint over HTTP — the bridge to a self-hosted RAG service.

    Contract: POST {url} with {"query": ..., "top_k": ...}; answer with a list
    of {"text": ..., "source": ..., "score": ...} objects (or {"results": [...]}).
    Most gateways can meet that with a few lines; anything more specific gets
    its own engine instead of growing this one.
    """

    def __init__(
        self,
        url: str,
        name: str = "knowledge",
        description: str = "",
        headers: Optional[Dict[str, str]] = None,
        timeout: float = 30.0,
    ) -> None:
        self.url = url
        self.name = name
        self.description = description
        self.headers = dict(headers or {})
        self.timeout = timeout

    def search(self, query: str, top_k: int = 5) -> List[Chunk]:
        payload = json.dumps({"query": query, "top_k": top_k}).encode("utf-8")
        headers = {"Content-Type": "application/json", **self.headers}
        request = urllib.request.Request(self.url, data=payload, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                data = json.loads(response.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            raise ProviderDown("store %r failed (HTTP %s)" % (self.name, exc.code)) from None
        except (urllib.error.URLError, OSError) as exc:
            raise ProviderDown("cannot reach store %r at %s: %s" % (self.name, self.url, exc)) from None
        except ValueError:
            raise ProviderDown("store %r answered with something that is not JSON" % self.name) from None
        rows = data.get("results") if isinstance(data, dict) else data
        chunks: List[Chunk] = []
        for row in rows or []:
            if isinstance(row, str):
                chunks.append(Chunk(text=row))
            elif isinstance(row, dict):
                chunks.append(
                    Chunk(
                        text=str(row.get("text") or row.get("content") or ""),
                        source=str(row.get("source") or row.get("url") or ""),
                        score=float(row.get("score") or 0.0),
                    )
                )
        return [chunk for chunk in chunks if chunk.text][: max(1, top_k)]


#: Engines that can be built from a CONFIG entry. Extras add their own.
_ENGINES: Dict[str, Callable[[str, Mapping[str, Any]], Store]] = {
    "memory": lambda name, entry: MemoryStore(
        name, entry.get("documents") or [], str(entry.get("description") or "")
    ),
    "http": lambda name, entry: HttpStore(
        str(entry.get("url") or ""),
        name=name,
        description=str(entry.get("description") or ""),
        headers=dict(entry.get("headers") or {}),
        timeout=float(entry.get("timeout") or 30.0),
    ),
}


def register_engine(name: str, factory: Callable[[str, Mapping[str, Any]], Store]) -> None:
    """Teach the runtime a store engine (chroma, qdrant, pgvector, …)."""
    _ENGINES[name.lower()] = factory


def engines() -> List[str]:
    return sorted(_ENGINES)


def _from_config(name: str, config: Mapping[str, Any]) -> Store:
    section = (config or {}).get("stores") or {}
    if name not in section:
        raise StoreNotFound(
            "knowledge store %r is not in CONFIG['stores'] (have: %s)"
            % (name, ", ".join(sorted(section)) or "none")
        )
    entry = section[name]
    if hasattr(entry, "search"):
        return entry  # an object supplied by the caller or an engine
    if not isinstance(entry, dict):
        raise StoreNotFound("store %r must be a dict in CONFIG['stores']" % name)
    if hasattr(entry.get("store"), "search"):
        return entry["store"]
    engine = str(entry.get("engine") or "memory").lower()
    factory = _ENGINES.get(engine)
    if factory is None:
        raise StoreNotFound(
            "store %r uses engine %r, which is not registered (have: %s)"
            % (name, engine, ", ".join(engines()))
        )
    store = factory(name, entry)
    if not getattr(store, "description", ""):
        store.description = str(entry.get("description") or "")
    return store


@dataclass
class Knowledge:
    """A store attached to an agent, with the node's own settings."""

    store: Store
    top_k: int = 5
    #: How to read the input for the search: a callable, a template string with
    #: `{input}`, or None (the input's question/query/text, else the input).
    query: Optional[Any] = None
    #: False forces the tool, True always pre-fetches, None decides by model.
    prefetch: Optional[bool] = None

    @property
    def name(self) -> str:
        return getattr(self.store, "name", "knowledge")

    @property
    def description(self) -> str:
        return getattr(self.store, "description", "")

    @property
    def tool_name(self) -> str:
        return "search_" + slug(self.name)

    def search(self, query: str) -> List[Chunk]:
        return self.store.search(query, self.top_k)


def resolve(attachment: Any, config: Mapping[str, Any]) -> Knowledge:
    """A knowledge item from the canvas or a hand-written file."""
    if isinstance(attachment, Knowledge):
        return attachment
    if hasattr(attachment, "search") and not isinstance(attachment, str):
        return Knowledge(attachment)
    if isinstance(attachment, str):
        return Knowledge(_from_config(attachment, config))
    raise StoreNotFound("knowledge attachment must be a store or a store name: %r" % (attachment,))


def query_for(knowledge: Knowledge, material: Any) -> str:
    """What to search with: the node's Query, else the input's own question."""
    configured = knowledge.query
    if callable(configured):
        return str(configured(material))
    if isinstance(configured, str) and configured:
        if "{{input}}" in configured:
            return configured.replace("{{input}}", str(material))
        if "{" in configured:
            try:
                return configured.format(input=material)
            except (KeyError, IndexError, ValueError):
                return configured
        # A path into the input, e.g. "input.value.question".
        path = configured
        for prefix in ("input.value.", "input."):
            if path.startswith(prefix):
                path = path[len(prefix):]
                break
        value: Any = material
        for part in path.split("."):
            if isinstance(value, dict):
                value = value.get(part)
            else:
                return configured
        return str(value) if value is not None else configured
    if isinstance(material, dict):
        for key in ("question", "query", "text"):
            if material.get(key):
                return str(material[key])
        return json.dumps(material, default=str)
    return str(material)


def block(attachments: Sequence[Knowledge]) -> str:
    """The "available knowledge" note in the system prompt."""
    if not attachments:
        return ""
    lines = ["## Available knowledge"]
    for knowledge in attachments:
        description = knowledge.description.strip() or "no description"
        lines.append(
            "- %s (%s) — %s" % (knowledge.name, knowledge.tool_name, description)
        )
    lines.append(
        "Search a store with its tool when the answer depends on what it holds. "
        "Quote what it says rather than guessing."
    )
    return "\n".join(lines)


def passages(chunks: Sequence[Chunk], limit: int = 2_000) -> str:
    """Chunks as text a model can read, with their sources."""
    parts: List[str] = []
    for index, chunk in enumerate(chunks, 1):
        text = chunk.text[:limit]
        source = (" (%s)" % chunk.source) if chunk.source else ""
        parts.append("[%d]%s %s" % (index, source, text))
    return "\n\n".join(parts)


def search_tool(knowledge: Knowledge) -> Dict[str, Any]:
    """The callable a `search_<store>` tool exposes, as a Tool-like pair."""
    def search(query: str, top_k: Optional[int] = None) -> str:
        """Search this store and return the closest passages."""
        chunks = knowledge.store.search(query, top_k or knowledge.top_k)
        return passages(chunks) or "no matching passages"

    search.__name__ = knowledge.tool_name
    search.__doc__ = "Search %r. %s" % (knowledge.name, knowledge.description)
    parameters = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "what to look for"},
            "top_k": {"type": "integer", "description": "how many passages (default %d)" % knowledge.top_k},
        },
        "required": ["query"],
    }
    return {"fn": search, "parameters": parameters}


@dataclass
class Prepared:
    """What an attachment contributes to one call."""

    note: str = ""
    tools: List[Tool] = field(default_factory=list)
    prefix: str = ""


def prepare(
    attachments: Sequence[Knowledge],
    material: Any,
    supports_tools: bool = True,
) -> Prepared:
    """The note, the search tools, and the passages for this input.

    One implementation for @agent and the harness session, so a station and a
    step behave identically when a store is wired to them.
    """
    if not attachments:
        return Prepared()
    tools: List[Tool] = []
    passages_text: List[str] = []
    for attachment in attachments:
        supplied = search_tool(attachment)
        tools.append(
            Tool(
                fn=supplied["fn"],
                name=attachment.tool_name,
                description="Search %r. %s" % (attachment.name, attachment.description),
                parameters=supplied["parameters"],
            )
        )
        should = attachment.prefetch
        if should is None:
            should = not supports_tools
        if should:
            chunks = attachment.search(query_for(attachment, material))
            if chunks:
                passages_text.append(
                    "## From %s\n%s" % (attachment.name, passages(chunks))
                )
    return Prepared(note=block(attachments), tools=tools, prefix="\n\n".join(passages_text))
