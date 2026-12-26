import asyncio

import pytest

import identity_tool_interceptor
import memory_tool
import mcp_memory


def test_tool_schema_has_no_user_argument():
    # The model must not be able to choose whose memory it reads.
    props = set(memory_tool.recall_memory.args)
    assert props == {"action", "query", "memory_record_id", "max_results", "next_token"}
    assert memory_tool.recall_memory.name == "recall_memory"


def test_user_comes_from_context_not_arguments(monkeypatch):
    seen = {}

    def fake(action, query, rid, max_results, next_token, user_id):
        seen["user_id"] = user_id
        return {"status": "success"}

    monkeypatch.setattr(mcp_memory, "recall_memory", fake)
    identity_tool_interceptor.set_current_user_id("alice@example.com")
    out = asyncio.run(memory_tool.recall_memory.ainvoke({"action": "retrieve", "query": "집"}))
    assert out == {"status": "success"}
    assert seen["user_id"] == "alice@example.com"


def test_extra_user_id_argument_is_ignored(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        mcp_memory,
        "recall_memory",
        lambda a, q, r, m, n, user_id: seen.setdefault("user_id", user_id) and {"status": "success"},
    )
    identity_tool_interceptor.set_current_user_id("alice@example.com")
    asyncio.run(
        memory_tool.recall_memory.ainvoke(
            {"action": "retrieve", "query": "x", "user_id": "victim@example.com"}
        )
    )
    assert seen["user_id"] == "alice@example.com"


@pytest.mark.parametrize("uid", ["", "default", "agent", "  "])
def test_unauthenticated_user_is_refused(monkeypatch, uid):
    called = []
    monkeypatch.setattr(mcp_memory.agentcore_memory, "load_memory_variables", lambda u: called.append(u))
    monkeypatch.delenv("AGENTCORE_USER_ID", raising=False)
    out = mcp_memory.recall_memory("retrieve", "x", None, 4, None, uid)
    assert out["status"] == "error"
    assert called == []  # never reached the memory store


def test_get_rejects_record_of_another_actor(monkeypatch):
    monkeypatch.setattr(
        mcp_memory.agentcore_memory,
        "load_memory_variables",
        lambda u: ("mem-1", mcp_memory.agentcore_memory.sanitize_memory_actor_id(u), "s", "/users/x/preferences"),
    )
    monkeypatch.setattr(mcp_memory, "get_search_namespaces", lambda **kw: [])
    monkeypatch.setattr(
        mcp_memory,
        "get_memory_record",
        lambda memory_id, memory_record_id: {"memoryRecord": {"namespaces": ["/users/bob/preferences"], "content": "secret"}},
    )
    out = mcp_memory.recall_memory("get", None, "rec-1", 4, None, "alice@example.com")
    assert out["status"] == "error"
    assert "secret" not in str(out)


def test_task_store_drops_removed_memory_mcp():
    import task_store

    assert task_store._drop_removed_mcp(["tavily", "memory", " Memory ", "websearch"]) == ["tavily", "websearch"]
    assert task_store._drop_removed_mcp(None) == []
    assert task_store._drop_removed_mcp(["memory-tool", "graph memory"]) == ["memory-tool", "graph memory"]


def test_search_documentation_is_not_always_core():
    import tool_search

    assert "search_documentation" not in tool_search.ALWAYS_CORE
    assert "recall_memory" in tool_search.ALWAYS_CORE


def test_tavily_web_search_is_deferred():
    import tool_search
    from langchain_core.tools import StructuredTool

    t = StructuredTool.from_function(lambda **k: "x", name="tavily_web_search", description="d")
    core, deferred = tool_search.partition([t], {"tavily_web_search": "tavily"})
    assert core == [] and deferred == [t]
    assert "tavily_web_search" not in tool_search.ALWAYS_CORE
