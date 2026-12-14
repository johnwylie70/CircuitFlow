"""stores — the Chroma engine behind the knowledge Store protocol."""

from __future__ import annotations

import sys

import pytest

from circuitflow import stores, vectorstore
from circuitflow.models.base import CircuitFlowError


def test_missing_chromadb_names_the_extra(monkeypatch):
    monkeypatch.setitem(sys.modules, "chromadb", None)
    with pytest.raises(CircuitFlowError, match=r"circuitflow\[stores\]"):
        stores.chroma_store("kb", path="/tmp/nowhere")


def test_chroma_store_roundtrip(tmp_path):
    chromadb = pytest.importorskip("chromadb")
    store = stores.chroma_store(
        "policies", path=str(tmp_path / "kb"),
        documents=["refunds are allowed within thirty days",
                   "passwords reset via the settings page"])
    assert store.search("refund window days", top_k=1)[0].text.startswith("refunds")
    # content-hash ids: re-adding the same text never duplicates
    assert store.add_documents(["refunds are allowed within thirty days"]) == 1
    assert store.search("anything", top_k=10)
    again = stores.chroma_store("policies", path=str(tmp_path / "kb"))
    assert again.search("settings page password", top_k=1)[0].text.startswith("passwords")


def test_chroma_via_config_engine(tmp_path):
    pytest.importorskip("chromadb")
    stores.register_engines()
    vectorstore.register("cfg-kb", stores.chroma_store(
        "cfg-kb", path=str(tmp_path / "cfgkb"),
        documents=["shipping takes five business days"]))
    out = vectorstore.search("cfg-kb", query="shipping days", top_k=1)
    assert "shipping" in out["context"]

    # and through CONFIG resolution, the declarative path:
    from circuitflow.knowledge import resolve
    knowledge = resolve("cfg2", {"stores": {"cfg2": {
        "engine": "chroma", "path": str(tmp_path / "cfg2"),
        "documents": ["warranty covers two years"]}}})
    assert "warranty" in knowledge.search("warranty years")[0].text


# ── qdrant / pgvector engines (stubbed clients: no servers, no installs) ────

import types as _types

import pytest as _pytest  # noqa: E402

from circuitflow.models.base import CircuitFlowError as _CFError
from circuitflow.stores import pgvector_store, qdrant_store, register_engines


def _install_qdrant_stub(monkeypatch):
    import math

    class _Models:
        class Distance:
            COSINE = "Cosine"

        @staticmethod
        def VectorParams(size=0, distance=None):
            return {"size": size, "distance": distance}

        @staticmethod
        def PointStruct(id=None, vector=None, payload=None):
            return _types.SimpleNamespace(id=id, vector=vector, payload=payload or {})

    class _Result:
        def __init__(self, points):
            self.points = points

    class _Client:
        def __init__(self, **kwargs):
            self.collections = {}

        def collection_exists(self, name):
            return name in self.collections

        def create_collection(self, collection_name=None, vectors_config=None):
            self.collections[collection_name] = []

        def upsert(self, collection_name=None, points=None):
            self.collections[collection_name].extend(points)

        def query_points(self, collection_name=None, query=None, limit=5):
            def cosine(a, b):
                dot = sum(x * y for x, y in zip(a, b))
                na = math.sqrt(sum(x * x for x in a)) or 1.0
                nb = math.sqrt(sum(y * y for y in b)) or 1.0
                return dot / (na * nb)

            scored = sorted(
                self.collections.get(collection_name, []),
                key=lambda p: cosine(query, p.vector), reverse=True)
            return _Result([_types.SimpleNamespace(
                payload=p.payload, score=cosine(query, p.vector)) for p in scored[:limit]])

    module = _types.ModuleType("qdrant_client")
    module.QdrantClient = _Client
    module.models = _Models
    monkeypatch.setitem(sys.modules, "qdrant_client", module)
    return module


def test_qdrant_store_search_with_embed(monkeypatch):
    _install_qdrant_stub(monkeypatch)
    vectors = {"returns policy": [1.0, 0.0], "shipping times": [0.0, 1.0],
               "refund": [0.9, 0.1]}
    store = qdrant_store(
        "FAQ", documents=["returns policy", "shipping times"],
        embed=lambda texts: [vectors[t] for t in texts])
    hits = store.search("refund", top_k=1)
    assert hits[0].text == "returns policy"
    assert hits[0].source == "FAQ"


def test_qdrant_strings_without_embed_say_so(monkeypatch):
    _install_qdrant_stub(monkeypatch)
    with _pytest.raises(_CFError, match="embed="):
        qdrant_store("FAQ", documents=["plain text, no vectors"])


def test_qdrant_missing_extra_names_it(monkeypatch):
    monkeypatch.setitem(sys.modules, "qdrant_client", None)
    with _pytest.raises(_CFError, match=r"circuitflow\[qdrant\]"):
        qdrant_store("FAQ", documents=[("t", [1.0])])


def _install_pg_stub(monkeypatch):
    executed = []

    class _Cursor:
        rows = []

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, sql, params=None):
            executed.append(("execute", sql, params))

        def executemany(self, sql, seq):
            executed.append(("executemany", sql, list(seq)))

        def fetchall(self):
            return self.rows

    class _Conn:
        def cursor(self):
            return _Cursor()

        def commit(self):
            pass

        def close(self):
            pass

    module = _types.ModuleType("psycopg")
    module.connect = lambda dsn: _Conn()
    monkeypatch.setitem(sys.modules, "psycopg", module)
    return executed


def test_pgvector_store_sql(monkeypatch):
    executed = _install_pg_stub(monkeypatch)
    store = pgvector_store("FAQ", dsn="postgresql://unused/db",
                           documents=[("returns policy", [1.0, 0.0, 0.0])])
    sqls = [e[1] for e in executed]
    assert any("CREATE TABLE IF NOT EXISTS" in s and "vector(3)" in s for s in sqls)
    inserts = [e for e in executed if e[0] == "executemany"][0]
    assert inserts[2][0][3].startswith("[1.0,")

    hits = store.search([1.0, 0.0, 0.0], top_k=2)
    assert hits == []  # stub returns no rows; SQL shape is what is asserted
    selects = [e for e in executed if "ORDER BY" in e[1]][0]
    assert "<=>" in selects[1] and selects[2][2] == 2


def test_pgvector_missing_extra_names_it(monkeypatch):
    monkeypatch.setitem(sys.modules, "psycopg", None)
    with _pytest.raises(_CFError, match=r"circuitflow\[pgvector\]"):
        pgvector_store("FAQ", dsn="postgresql://unused/db",
                       documents=[("t", [1.0])])


def test_register_engines_resolves_qdrant_from_config(monkeypatch):
    _install_qdrant_stub(monkeypatch)
    register_engines()
    from circuitflow.knowledge import _from_config

    vectors = {"returns policy": [1.0, 0.0]}
    config = {"stores": {"FAQ": {
        "engine": "qdrant", "documents": ["returns policy"],
        "embed": lambda texts: [vectors[t] for t in texts]}}}
    store = _from_config("FAQ", config)
    assert store.search([1.0, 0.0])[0].text == "returns policy"
