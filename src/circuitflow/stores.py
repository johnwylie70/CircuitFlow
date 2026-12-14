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

Three engines ship: Chroma (zero-infra local default, its embedding
model downloads once on first use), Qdrant (`circuitflow[qdrant]`,
local file or your server) and pgvector (`circuitflow[pgvector]`, your
Postgres plus the vector extension). Chroma embeds for you; the other
two take pre-vectorized documents or an `embed=` callable — stated in
their entries below, not hidden. Anything else plugs in through
`knowledge.register_engine` — a factory function, not a fork. The
library is a thin layer over the industry stores and never a vector
database itself (§11).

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



# ── shared document/vector handling (qdrant, pgvector) ────────────────────

def _is_vector(value: Any) -> bool:
    return (isinstance(value, (list, tuple)) and bool(value)
            and all(isinstance(x, (int, float)) for x in value))


def _coerce_documents(documents, embed) -> List[Any]:
    """[(text, vector|None, source)] from strings, dicts, or (text, vector)."""
    items = []
    for doc in documents or ():
        if isinstance(doc, dict):
            items.append([str(doc.get("text") or doc.get("content") or ""),
                          doc.get("vector") or doc.get("embedding"),
                          doc.get("source")])
        elif isinstance(doc, (tuple, list)) and len(doc) == 2 and _is_vector(doc[1]):
            items.append([str(doc[0]), list(doc[1]), None])
        else:
            items.append([str(doc), None, None])
    missing = [i for i, item in enumerate(items) if item[1] is None]
    if missing:
        if embed is None:
            raise CircuitFlowError(
                "this store engine does not embed for you — pass embed= a "
                "callable (texts -> vectors), or documents as (text, vector) pairs")
        vectors = embed([items[i][0] for i in missing])
        for pos, vec in zip(missing, vectors):
            items[pos][1] = list(vec)
    return [(t, list(v), src) for t, v, src in items if t]


def _query_vector(query, embed) -> List[float]:
    if _is_vector(query):
        return [float(x) for x in query]
    if embed is None:
        raise CircuitFlowError(
            "search needs embed= (a callable texts -> vectors) or a vector query")
    return [float(x) for x in embed([str(query or "")])[0]]


def _dim_of(items, dim):
    if dim:
        return int(dim)
    for _text, vec, _src in items:
        if vec:
            return len(vec)
    raise CircuitFlowError(
        "vector dimension unknown — pass dim=, an embed= callable, or "
        "documents carrying vectors")


# ── Qdrant ────────────────────────────────────────────────────────────────

def _qdrant_client():
    try:
        import qdrant_client
    except ImportError:
        raise CircuitFlowError(
            "the qdrant store engine needs qdrant-client — pip install "
            "circuitflow[qdrant]")
    return qdrant_client


class QdrantStore:
    """A Qdrant collection behind the knowledge Store protocol.

    Local by default (file under `.circuitflow/stores/`), or `url=` for
    your Qdrant server. Documents are (text, vector) pairs/dicts or plain
    strings with an `embed=` callable — Qdrant does not embed for you.
    """

    def __init__(self, name: str, *, url: Optional[str] = None,
                 path: Optional[str] = None, documents=None,
                 description: str = "", embed=None, dim: Optional[int] = None,
                 api_key: Optional[str] = None) -> None:
        qc = _qdrant_client()
        self.name = name
        self.description = description
        self._embed = embed
        self._collection = slug(name)
        if url:
            self._client = qc.QdrantClient(url=url, api_key=api_key)
        else:
            self.path = str(path or Path(".circuitflow") / "stores" / (slug(name) + "-qdrant"))
            self._client = qc.QdrantClient(path=self.path)
        self._dim = dim
        items = _coerce_documents(documents, embed)
        if items or dim:
            self._ensure_collection(_dim_of(items, dim))
        if items:
            self._upsert(items)

    def _ensure_collection(self, dim: int) -> None:
        qc = _qdrant_client()
        try:
            exists = self._client.collection_exists(self._collection)
        except Exception:
            exists = False
        if not exists:
            self._client.create_collection(
                collection_name=self._collection,
                vectors_config=qc.models.VectorParams(
                    size=int(dim), distance=qc.models.Distance.COSINE))

    def _upsert(self, items) -> int:
        import uuid as _uuid

        qc = _qdrant_client()
        points = [
            qc.models.PointStruct(
                id=str(_uuid.uuid5(_uuid.NAMESPACE_URL, "%s:%s" % (self.name, text))),
                vector=[float(x) for x in vec],
                payload={"text": text, "source": src or self.name})
            for text, vec, src in items
        ]
        self._client.upsert(collection_name=self._collection, points=points)
        return len(points)

    def add_documents(self, documents, sources=None) -> int:
        items = _coerce_documents(documents, self._embed)
        if sources:
            items = [(t, v, sources[i] if i < len(sources) else s)
                     for i, (t, v, s) in enumerate(items)]
        if not items:
            return 0
        self._ensure_collection(_dim_of(items, self._dim))
        return self._upsert(items)

    def search(self, query, top_k: int = 5) -> List[Chunk]:
        vec = _query_vector(query, self._embed)
        try:
            result = self._client.query_points(
                collection_name=self._collection, query=vec, limit=max(1, top_k))
            points = result.points
        except AttributeError:  # older qdrant-client search API
            points = self._client.search(
                collection_name=self._collection, query_vector=vec, limit=max(1, top_k))
        chunks = []
        for point in points:
            payload = getattr(point, "payload", None) or {}
            text = payload.get("text")
            if not text:
                continue
            chunks.append(Chunk(text=text,
                                source=str(payload.get("source") or self.name),
                                score=float(getattr(point, "score", 0.0) or 0.0)))
        return chunks


def qdrant_store(name: str, documents=None, *, url: Optional[str] = None,
                 path: Optional[str] = None, description: str = "",
                 embed=None, dim: Optional[int] = None) -> QdrantStore:
    """Construct a Qdrant-backed store directly (hand-written code)."""
    return QdrantStore(name, url=url, path=path, documents=documents,
                       description=description, embed=embed, dim=dim)


def _qdrant_factory(name: str, entry: Mapping[str, Any]) -> QdrantStore:
    return QdrantStore(name, url=entry.get("url"), path=entry.get("path"),
                       documents=entry.get("documents"),
                       description=str(entry.get("description") or ""),
                       embed=entry.get("embed"), dim=entry.get("dim"))


# ── pgvector ──────────────────────────────────────────────────────────────

def _psycopg():
    try:
        import psycopg
    except ImportError:
        raise CircuitFlowError(
            "the pgvector store engine needs psycopg — pip install "
            "circuitflow[pgvector] (and the pgvector extension in your Postgres)")
    return psycopg


def _vec_literal(vec) -> str:
    return "[" + ",".join(repr(float(x)) for x in vec) + "]"


class PgVectorStore:
    """A pgvector table in your Postgres behind the Store protocol.

    One table per store (named by slug), cosine distance (`<=>`).
    Documents are (text, vector) pairs/dicts or plain strings with an
    `embed=` callable — Postgres stores vectors, it does not make them.
    """

    def __init__(self, name: str, *, dsn: str, documents=None,
                 description: str = "", embed=None, dim: Optional[int] = None) -> None:
        psycopg = _psycopg()
        self.name = name
        self.description = description
        self._embed = embed
        self._table = '"%s"' % slug(name).replace('"', '""')
        self._conn = psycopg.connect(dsn)
        self._dim = dim
        items = _coerce_documents(documents, embed)
        if items or dim:
            self._ensure_table(_dim_of(items, dim))
        if items:
            self._insert(items)

    def _ensure_table(self, dim: int) -> None:
        with self._conn.cursor() as cur:
            cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
            cur.execute(
                "CREATE TABLE IF NOT EXISTS %s (id TEXT PRIMARY KEY, text TEXT NOT NULL,"
                " source TEXT, embedding vector(%d) NOT NULL)" % (self._table, int(dim)))
        self._conn.commit()

    def _insert(self, items) -> int:
        import hashlib

        with self._conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO %s (id, text, source, embedding) VALUES (%%s, %%s, %%s, %%s::vector)"
                " ON CONFLICT (id) DO UPDATE SET text = EXCLUDED.text,"
                " source = EXCLUDED.source, embedding = EXCLUDED.embedding" % self._table,
                [(hashlib.sha256(t.encode("utf-8")).hexdigest()[:32], t, s or self.name,
                  _vec_literal(v)) for t, v, s in items])
        self._conn.commit()
        return len(items)

    def add_documents(self, documents, sources=None) -> int:
        items = _coerce_documents(documents, self._embed)
        if sources:
            items = [(t, v, sources[i] if i < len(sources) else s)
                     for i, (t, v, s) in enumerate(items)]
        if not items:
            return 0
        self._ensure_table(_dim_of(items, self._dim))
        return self._insert(items)

    def search(self, query, top_k: int = 5) -> List[Chunk]:
        vec = _vec_literal(_query_vector(query, self._embed))
        with self._conn.cursor() as cur:
            cur.execute(
                "SELECT text, source, 1 - (embedding <=> %s::vector) AS score"
                " FROM " + self._table + " ORDER BY embedding <=> %s::vector LIMIT %s",
                (vec, vec, max(1, int(top_k))))
            rows = cur.fetchall()
        return [Chunk(text=t, source=str(s or self.name), score=float(score))
                for t, s, score in rows]

    def close(self) -> None:
        self._conn.close()


def pgvector_store(name: str, documents=None, *, dsn: str,
                   description: str = "", embed=None,
                   dim: Optional[int] = None) -> PgVectorStore:
    """Construct a pgvector-backed store directly (hand-written code)."""
    return PgVectorStore(name, dsn=dsn, documents=documents,
                         description=description, embed=embed, dim=dim)


def _pgvector_factory(name: str, entry: Mapping[str, Any]) -> PgVectorStore:
    return PgVectorStore(name, dsn=str(entry.get("dsn") or ""),
                         documents=entry.get("documents"),
                         description=str(entry.get("description") or ""),
                         embed=entry.get("embed"), dim=entry.get("dim"))


def register_engines() -> List[str]:
    """Register the vector engines (chroma, qdrant, pgvector) with the
    knowledge runtime, for CONFIG ``engine=`` resolution.

    Idempotent. Returns the engine names now available (core + these).
    Registration itself imports no backend — each engine pulls its own
    client (and names its pip extra) only when a store is constructed.
    """
    register_engine("chroma", _chroma_factory)
    register_engine("qdrant", _qdrant_factory)
    register_engine("pgvector", _pgvector_factory)
    from .knowledge import engines
    return engines()


__all__ = ["ChromaStore", "chroma_store", "QdrantStore", "qdrant_store",
           "PgVectorStore", "pgvector_store", "register_engines"]
