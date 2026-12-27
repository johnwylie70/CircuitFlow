"""Tests for model search (catalog wildcards + mocked Hugging Face Hub)."""

from __future__ import annotations

import sys
import types

import pytest

from circuitflow_finetune import SearchError, search_models


def test_catalog_wildcard_and_substring():
    hits = search_models("qwen3*", source="catalog")
    ids = [h["id"] for h in hits]
    assert "Qwen/Qwen3-8B" in ids and "Qwen/Qwen3-0.6B" in ids
    assert all(h["source"] == "catalog" for h in hits)
    assert all("params_b" in h for h in hits)
    assert search_models("Qwen3-8B".lower(), source="catalog")[0]["id"] == "Qwen/Qwen3-8B"
    assert search_models("zzz-nothing*", source="catalog") == []


def test_hub_search_wildcards_and_limit(monkeypatch):
    seen = {}

    class Info:
        def __init__(self, modelId, downloads=10, likes=1, gated=False):
            self.modelId, self.downloads, self.likes, self.gated = modelId, downloads, likes, gated

    class HfApi:
        def list_models(self, **kwargs):
            seen.update(kwargs)
            return [Info("Qwen/Qwen4-7B", 500), Info("Qwen/Qwen4-14B", 200),
                    Info("Qwen/Qwen3-8B", 999), Info("other/Model", 1)]

    mod = types.ModuleType("huggingface_hub")
    mod.HfApi = HfApi
    monkeypatch.setitem(sys.modules, "huggingface_hub", mod)
    monkeypatch.delenv("HF_TOKEN", raising=False)
    hits = search_models("qwen4*", source="huggingface", limit=1)
    assert seen["search"] == "qwen4"
    assert len(hits) == 1 and hits[0]["id"] == "Qwen/Qwen4-7B"
    assert hits[0]["downloads"] == 500 and hits[0]["source"] == "huggingface"
    all_hits = search_models("qwen4*", source="huggingface", limit=10)
    assert {h["id"] for h in all_hits} == {"Qwen/Qwen4-7B", "Qwen/Qwen4-14B"}


def test_auto_merges_catalog_and_hub(monkeypatch):
    class Info:
        modelId = "Qwen/Qwen3-4B-Instruct-2507"
        downloads = 5
        likes = 1
        gated = None

    class HfApi:
        def list_models(self, **kwargs):
            return [Info()]

    mod = types.ModuleType("huggingface_hub")
    mod.HfApi = HfApi
    monkeypatch.setitem(sys.modules, "huggingface_hub", mod)
    hits = search_models("qwen3*", source="auto", limit=20)
    sources = [h["source"] for h in hits]
    assert "catalog" in sources and "huggingface" in sources
    assert len({h["id"] for h in hits}) == len(hits)  # deduped


def test_search_errors(monkeypatch):
    with pytest.raises(ValueError, match="empty"):
        search_models("  ", source="catalog")
    with pytest.raises(ValueError, match="source must be"):
        search_models("x", source="bogus")
    mod = types.ModuleType("huggingface_hub")

    class Broken:
        def list_models(self, **kwargs):
            raise RuntimeError("network down")

    mod.HfApi = Broken
    monkeypatch.setitem(sys.modules, "huggingface_hub", mod)
    with pytest.raises(SearchError, match="network down"):
        search_models("qwen*", source="huggingface")


def test_cli_search_catalog_and_json(capsys):
    from circuitflow_finetune.__main__ import main

    assert main(["search", "qwen3*", "--source", "catalog", "--limit", "2"]) == 0
    out = capsys.readouterr().out
    assert "Qwen/Qwen3-" in out and "catalog" in out
    assert main(["search", "qwen3*", "--source", "catalog", "--json"]) == 0
    import json

    data = json.loads(capsys.readouterr().out)
    assert data[0]["source"] == "catalog"
    assert main(["search", "zzzz-nope*", "--source", "catalog"]) == 1
