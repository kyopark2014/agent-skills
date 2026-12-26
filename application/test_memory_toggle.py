import asyncio

import chat
import langgraph_agent


class _Stop(Exception):
    pass


def _registered_tool_names(monkeypatch, memory_enabled):
    """Run create_agent only as far as the point where MCP config is loaded."""
    monkeypatch.setattr(chat, "memory_enabled", memory_enabled)
    seen = {}

    async def fake_ensure(*a, **k):
        return None

    def stop_at_mcp(mcp_servers):
        # create_agent has built `tools` (builtin + optional memory) by now.
        frame = __import__("sys")._getframe(1)
        seen["names"] = [t.name for t in frame.f_locals["tools"]]
        raise _Stop

    monkeypatch.setattr(chat, "ensure_checkpointer", fake_ensure)
    monkeypatch.setattr(chat.mcp_config, "load_selected_config", stop_at_mcp)
    try:
        asyncio.run(chat.create_agent([], []))
    except _Stop:
        pass
    return seen["names"]


def test_memory_tool_registered_only_when_enabled(monkeypatch):
    off = _registered_tool_names(monkeypatch, False)
    on = _registered_tool_names(monkeypatch, True)
    assert "recall_memory" not in off
    assert on.count("recall_memory") == 1
    assert sorted(set(on) - set(off)) == ["recall_memory"]


def test_guidance_follows_the_toggle(monkeypatch):
    monkeypatch.setattr(chat, "memory_enabled", True)
    on = chat.append_tool_guidance_to_prompt("base", [], [])
    monkeypatch.setattr(chat, "memory_enabled", False)
    off = chat.append_tool_guidance_to_prompt("base", [], [])
    assert "recall_memory" in on
    assert "recall_memory" not in off
    assert off == "base"


def test_agent_cache_key_includes_memory_toggle():
    import inspect

    src = inspect.getsource(chat._run_langgraph_agent_impl)
    assert "_active_memory == memory_enabled" in src
    assert "_active_memory = memory_enabled" in src
