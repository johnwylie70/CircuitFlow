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
