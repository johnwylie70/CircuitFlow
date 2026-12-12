"""Knowledge: stores announced, searched as tools, or pre-fetched."""

from __future__ import annotations

import json

import pytest

from circuitflow import agent, knowledge
from circuitflow.knowledge import (
    Chunk,
    HttpStore,
    Knowledge,
    MemoryStore,
    StoreNotFound,
    block,
    passages,
    query_for,
    register_engine,
    resolve,
    search_tool,
)
from circuitflow.models.base import Reply, ToolCall
from support import ScriptedModel, serve


class FakeStore:
    name = "Product FAQ"
    description = "Returns, delivery times and sizing."

    def __init__(self, chunks=None):
        self.chunks = chunks or [Chunk("Returns are accepted for 30 days.", "faq#1", 1.0)]
        self.queries = []

    def search(self, query, top_k=5):
        self.queries.append((query, top_k))
        return self.chunks[:top_k]


def test_a_memory_store_ranks_by_keyword_overlap():
    store = MemoryStore("Docs", ["delivery takes two days", "returns are free within 30 days"])
    hits = store.search("how long is delivery")
    assert hits and "delivery" in hits[0].text


def test_an_http_store_speaks_the_search_contract():
    def responder(path, headers, body):
        assert body["query"] == "delivery"
        return 200, {}, {"results": [{"text": "Two days.", "source": "faq#2", "score": 0.9}]}

    with serve(responder) as server:
        store = HttpStore(server.url + "/search", name="FAQ", description="policy")
        chunks = store.search("delivery", 3)
    assert chunks[0].text == "Two days."
    assert chunks[0].source == "faq#2"


def test_a_store_name_resolves_from_config():
    store = FakeStore()
    resolved = resolve("Product FAQ", {"stores": {"Product FAQ": {"store": store}}})
    assert resolved.name == "Product FAQ"
    assert resolved.search("returns")[0].text.startswith("Returns")


def test_a_missing_store_lists_what_exists():
    with pytest.raises(StoreNotFound, match="Product FAQ"):
        resolve("Product FAQ", {"stores": {}})


def test_an_engine_can_be_registered():
    register_engine("fake", lambda name, entry: FakeStore())
    resolved = resolve("Other", {"stores": {"Other": {"engine": "fake"}}})
    assert resolved.name == "Product FAQ"  # the engine decides the store's own name


def test_the_query_defaults_to_the_inputs_question():
    store = FakeStore()
    attachment = Knowledge(store)
    assert query_for(attachment, {"question": "do you deliver?"}) == "do you deliver?"
    assert query_for(attachment, {"query": "sizing"}) == "sizing"
    assert "priority" in query_for(attachment, {"priority": 3})


def test_the_query_can_be_a_path_or_a_template():
    store = FakeStore()
    assert query_for(Knowledge(store, query="input.value.question"), {"question": "hi"}) == "hi"
    assert query_for(Knowledge(store, query="{{input}}" ), "hello") == "hello"
    assert query_for(Knowledge(store, query=lambda material: "custom"), {}) == "custom"


def test_the_available_knowledge_block_names_the_store_and_its_tool():
    text = block([Knowledge(FakeStore())])
    assert "Available knowledge" in text
    assert "Product FAQ" in text
    assert "search_product_faq" in text


def test_passages_carry_sources_and_numbers():
    text = passages([Chunk("first", "a#1"), Chunk("second", "a#2")])
    assert "[1] (a#1) first" in text
    assert "[2] (a#2) second" in text


def test_the_search_tool_is_named_after_the_store():
    supplied = search_tool(Knowledge(FakeStore()))
    assert supplied["fn"].__name__ == "search_product_faq"
    assert supplied["parameters"]["required"] == ["query"]


# ── In an agent ─────────────────────────────────────────────────────────────


def test_an_agent_gets_the_note_and_a_search_tool():
    store = FakeStore()
    model = ScriptedModel(
        Reply(text="", tool_calls=[ToolCall(id="c1", name="search_product_faq", arguments={"query": "returns"})]),
        Reply(text="30 days."),
    )

    @agent(model=model, knowledge=[store])
    def answer(ticket: dict) -> str:
        "Answer from the shop knowledge."

    assert answer({"question": "what is the return window?"}) == "30 days."
    system = model.calls[0]["messages"][0]["content"]
    assert "Available knowledge" in system
    assert store.queries == [("returns", 5)]
    tool_schema = model.calls[0]["tools"][0]["function"]
    assert tool_schema["name"] == "search_product_faq"


def test_a_model_without_tools_gets_the_passages_prefetched():
    store = FakeStore()

    class NoTools:
        name = "on-device"
        window = 4096
        supports_tools = False

        def __init__(self):
            self.calls = []

        def complete(self, messages, tools=None, **kwargs):
            self.calls.append({"messages": list(messages), "tools": tools})
            return Reply(text="30 days.")

    model = NoTools()

    @agent(model=model, knowledge=[store])
    def answer(ticket: dict) -> str:
        "Answer from the shop knowledge."

    assert answer({"question": "return window?"}) == "30 days."
    assert store.queries == [("return window?", 5)]
    user = model.calls[0]["messages"][1]["content"]
    assert "From Product FAQ" in user
    assert "Returns are accepted" in user
    assert model.calls[0]["tools"] is None


def test_prefetch_can_be_forced_or_refused():
    store = FakeStore()
    model = ScriptedModel(Reply(text="ok"))

    @agent(model=model, knowledge=[Knowledge(store, prefetch=True)])
    def forced(ticket: dict) -> str:
        "Answer."

    forced({"question": "q"})
    assert store.queries == [("q", 5)]

    store.queries.clear()

    @agent(model=model, knowledge=[Knowledge(store, prefetch=False)])
    def refused(ticket: dict) -> str:
        "Answer."

    refused({"question": "q"})
    assert store.queries == []


def test_a_store_can_be_named_in_the_files_config():
    store = FakeStore()
    source = (
        "from circuitflow import agent\n"
        "@agent(model=MODEL, knowledge=['Product FAQ'])\n"
        "def answer(ticket: dict) -> str:\n"
        "    'Answer from knowledge.'\n"
    )
    model = ScriptedModel(Reply(text="done"))
    namespace = {"__name__": "flow_module", "MODEL": model}
    exec(source, namespace)
    namespace["CONFIG"] = {"stores": {"Product FAQ": {"store": store}}}
    assert namespace["answer"]({"question": "returns?"}) == "done"
    # A tool-capable model is told the store exists and gets its search tool;
    # it searches only if it decides to.
    system = model.calls[0]["messages"][0]["content"]
    assert "Product FAQ" in system
    names = [schema["function"]["name"] for schema in model.calls[0]["tools"]]
    assert "search_product_faq" in names
