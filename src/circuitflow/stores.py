"""Vector store engines — the §11 interface, with Chroma as the default.

The core ships the memory/keyword and HTTP stores (`knowledge.py`).
This module adds the real vector backend behind the same
`search(query, top_k) -> [Chunk]` protocol:

    pip install circuitflow[stores]

    from circuitflow.stores import chroma_store, register_engines
    register_engines()                       # CONFIG engine="chroma" now resolves
    store = chroma_store("policies", documents=[...], path="./kb")
    store.add_documents(["new policy text"])
    chunks = store.search("refund window", top_k=3)

or declaratively through CONFIG, like every other engine:

    CONFIG = {"stores": {"policies": {"engine": "chroma", "path": "./kb",
                                      "documents": ["..."]}}}

Chroma is the zero-infra default (local persistent client, its default
embedding model downloads once on first use). Embeddings and backends
stay pluggable through `knowledge.register_engine` — qdrant/pgvector
are a factory function each, not a fork. The library is a thin layer
over the industry stores and never a vector database itself (§11).

Scores: Chroma distances become ``1 / (1 + distance)`` so higher is
always closer, matching the Chunk convention. (onnxruntime — which
chromadb depends on — has no Python 3.15 wheel yet; on 3.15 the named
error below is the behaviour until upstream ships one.)
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from .debuglog import get_logger
from .knowledge import Chunk, register_engine, slug
from .models.base import CircuitFlowError

_log = get_logger("stores")


def _chromadb():
    try:
        import chromadb
    except ImportError:
        raise CircuitFlowError(
            "the chroma store engine needs chromadb — pip install "
            "circuitflow[stores] (note: its onnxruntime dependency has "
            "no Python 3.15 wheel yet)")
    return chromadb


class ChromaStore:
    """A Chroma collection behind the knowledge Store protocol."""

    def __init__(self, name: str, path: Optional[str] = None,
                 documents: Optional[Iterable[str]] = None,
                 description: str = "") -> None:
        chromadb = _chromadb()
        self.name = name
        self.description = description
        self.path = str(path or Path(".circuitflow") / "stores" / slug(name))
        client = chromadb.PersistentClient(
            path=self.path,
            settings=chromadb.config.Settings(anonymized_telemetry=False),
        )
        self._collection = client.get_or_create_collection(slug(name))
        if documents:
            self.add_documents(list(documents))

    def add_documents(self, documents: Sequence[str],
                      sources: Optional[Sequence[str]] = None) -> int:
        """Upsert documents; returns how many were written.

        Ids are stable per (store, index-in-this-batch + existing count)
        is NOT guaranteed across calls — callers who re-add the same
        corpus should pass explicit ids via a fresh store path, or rely
        on upsert-by-content-hash: ids here are content hashes, so
        re-adding identical text is a no-op rewrite, never a duplicate.
        """
        import hashlib

        texts = [d for d in documents if d and d.strip()]
        if not texts:
            return 0
        ids = [hashlib.sha256(t.encode("utf-8")).hexdigest()[:32] for t in texts]
        metadatas = [
            {"source": sources[i] if sources and i < len(sources) else self.name}
            for i in range(len(texts))
        ]
        self._collection.upsert(ids=ids, documents=texts, metadatas=metadatas)
        _log.debug("chroma store %s: upserted %d documents", self.name, len(texts))
        return len(texts)

    def search(self, query: str, top_k: int = 5) -> List[Chunk]:
        if self._collection.count() == 0:
            return []
        result = self._collection.query(
            query_texts=[query or ""], n_results=max(1, top_k))
        documents = (result.get("documents") or [[]])[0]
        ids = (result.get("ids") or [[]])[0]
        metadatas = (result.get("metadatas") or [[]])[0]
        distances = (result.get("distances") or [[]])[0]
        chunks: List[Chunk] = []
        for i, text in enumerate(documents):
            if not text:
                continue
            meta = metadatas[i] if i < len(metadatas) and metadatas[i] else {}
            source = str(meta.get("source") or (ids[i] if i < len(ids) else self.name))
            distance = float(distances[i]) if i < len(distances) and distances[i] is not None else 0.0
            chunks.append(Chunk(text=text, source=source,
                                score=1.0 / (1.0 + distance)))
        return chunks


def chroma_store(name: str, documents: Optional[Iterable[str]] = None,
                 path: Optional[str] = None, description: str = "") -> ChromaStore:
    """Construct a Chroma-backed store directly (hand-written code)."""
    return ChromaStore(name, path=path, documents=documents, description=description)


def _chroma_factory(name: str, entry: Mapping[str, Any]) -> ChromaStore:
    return ChromaStore(
        name,
        path=entry.get("path"),
        documents=entry.get("documents"),
        description=str(entry.get("description") or ""),
    )


def register_engines() -> List[str]:
    """Register the vector engines with the knowledge runtime.

    Idempotent. Returns the engine names now available (core + these).
    Importing this module does not register anything — registration is
    the deliberate act that pulls chromadb in.
    """
    register_engine("chroma", _chroma_factory)
    from .knowledge import engines
    return engines()


__all__ = ["ChromaStore", "chroma_store", "register_engines"]
