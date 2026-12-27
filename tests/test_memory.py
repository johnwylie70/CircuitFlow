"""F2: cross-session memory — memory(key, persist=), remember/recall."""

from circuitflow.memory import InMemoryMemory, Memory, SqliteMemory, memory


def test_remember_and_recall_returns_closest_first():
    mem = memory("user-1", persist=InMemoryMemory())
    mem.remember("Prefers email over phone")
    mem.remember("Lives in Lisbon")
    mem.remember("Prefers morning calls")
    chunks = mem.recall("phone")
    assert chunks and "phone" in chunks[0].text.lower()
    assert all(c.source == "user-1" for c in mem.recall("lives"))


def test_recall_without_query_is_newest_first():
    mem = memory("dev", persist=InMemoryMemory())
    mem.remember("first note")
    mem.remember("second note")
    chunks = mem.recall()
    assert [c.text for c in chunks] == ["second note", "first note"]


def test_keys_are_isolated():
    backend = InMemoryMemory()
    a, b = memory("alice", persist=backend), memory("b", persist=backend)
    a.remember("alice prefers email")
    assert b.recall("email") == []
    assert a.recall("prefers")


def test_top_k_caps_and_empty_memory():
    mem = memory("k", persist=InMemoryMemory(), top_k=2)
    for i in range(5):
        mem.remember("note about shipping %d" % i)
    assert len(mem.recall("shipping")) <= 2
    assert mem.recall("nothing matches this") == []


def test_sqlite_memory_persists_across_instances(tmp_path):
    path = str(tmp_path / "mem.db")
    a = SqliteMemory(str(path))
    m1 = memory("user-1", persist=a)
    m1.remember("prefers email")
    a.close()
    m2 = memory("user-1", persist=SqliteMemory(str(path)))
    assert "prefers email" in m2.recall("prefers")[0].text
    assert memory("other", persist=SqliteMemory(str(path))).recall("prefers") == []


def test_backend_contract_is_validated():
    import pytest
    class NotAMemory:
        pass

    try:
        memory("k", persist=object())
        raise AssertionError("expected ValueError")
    except ValueError:
        pass


def test_remember_rejects_empty_text():
    mem = memory("k", persist=InMemoryMemory())
    try:
        mem.remember("   ")
        raise AssertionError("expected ValueError")
    except ValueError:
        pass


def test_recall_tool_shape_and_output():
    mem = memory("user-1", persist=InMemoryMemory())
    mem.remember("prefers email over phone")
    tool = mem.tool()
    assert tool.name == "recall"
    out = tool.fn("email")
    assert "prefers email" in out
    assert tool.fn("zzz nothing") == "no remembered notes"


def test_memory_is_a_named_object():
    mem = memory("user-1", persist=InMemoryMemory())
    assert isinstance(mem, Memory)
    assert mem.key == "user-1"