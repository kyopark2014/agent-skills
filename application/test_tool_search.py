"""Unit tests for client-side tool search (tool_search.py)."""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

import boto3
import pytest
from langchain_aws import ChatBedrock, ChatBedrockConverse
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool

import tool_search as ts


def _tool(name: str, desc: str = "", args: dict | None = None):
    props = args or {"q": {"type": "string", "description": "query"}}

    def fn(**kwargs) -> str:  # pragma: no cover - never executed
        return name

    return StructuredTool.from_function(
        func=fn,
        name=name,
        description=desc or f"{name} tool",
        args_schema={
            "type": "object",
            "properties": props,
        },
    )


def _vault_tools():
    return [
        _tool(f"vault_{n}", f"vault {n} note operation")
        for n in ("read", "write", "append", "delete", "list", "search", "tree", "graph")
    ]


def _build():
    builtin = [
        _tool(n)
        for n in (
            "execute_code",
            "bash",
            "write_file",
            "read_file",
            "grep",
            "get_current_time",
            "view_image",
            "upload_file_to_s3",
            "get_markdown",
            "get_raw_text",
            "get_skill_instructions",
        )
    ]
    vault = _vault_tools()
    wiki = [_tool("wiki_search")] + [_tool(f"wiki_{i}") for i in range(6)]
    small = [_tool("get_weather"), _tool("get_short_term_forecast")]
    drive = [_tool(f"drive_{i}") for i in range(8)]
    servers = {t.name: "use-vault" for t in vault}
    servers.update({t.name: "knowledge-wiki" for t in wiki})
    servers.update({t.name: "korea-weather" for t in small})
    servers.update({t.name: "drive" for t in drive})
    return builtin + vault + wiki + small + drive, servers


def test_partition_rules():
    tools, servers = _build()
    core, deferred = ts.partition(tools, servers)
    core_names = {t.name for t in core}
    deferred_names = {t.name for t in deferred}

    # only ALWAYS_CORE tools stay bound
    assert core_names <= ts.ALWAYS_CORE
    assert {"execute_code", "bash", "grep", "get_skill_instructions"} <= core_names
    # everything else is deferred: builtins, large servers, small servers, drive
    assert {"view_image", "upload_file_to_s3", "get_markdown", "get_raw_text"} <= deferred_names
    assert "vault_read" in deferred_names
    assert "wiki_search" in deferred_names
    assert {"get_weather", "get_short_term_forecast"} <= deferred_names
    assert all(f"drive_{i}" in deferred_names for i in range(8))
    assert core_names.isdisjoint(deferred_names)
    assert len(core) + len(deferred) == len(tools)


def test_small_server_is_deferred():
    tools = [_tool("a"), _tool("b")]
    core, deferred = ts.partition(tools, {"a": "tiny", "b": "tiny"})
    assert core == [] and [t.name for t in deferred] == ["a", "b"]


def test_unmapped_tools_are_deferred_unless_always_core():
    skill_tool, core_tool = _tool("some_skill_tool"), _tool("bash")
    core, deferred = ts.partition([skill_tool, core_tool], {})
    assert core == [core_tool] and deferred == [skill_tool]


def test_apply_off_switch(monkeypatch):
    monkeypatch.setenv("TOOL_SEARCH_ENABLED", "0")
    monkeypatch.setenv("TOOL_SEARCH_MIN_DEFERRED", "5")
    tools, servers = _build()
    out, cfg, hint = ts.apply(tools, servers)
    assert out is tools and cfg is None and hint == ""


def test_enabled_by_default_but_small_sets_unchanged(monkeypatch):
    monkeypatch.delenv("TOOL_SEARCH_ENABLED", raising=False)
    monkeypatch.delenv("TOOL_SEARCH_MIN_DEFERRED", raising=False)
    assert ts.is_enabled()

    # Few deferred tools (below the default threshold of 15): nothing changes.
    small = [_tool("execute_code"), _tool("view_image"), _tool("vault_a"), _tool("vault_b")]
    out, cfg, hint = ts.apply(small, {"vault_a": "use-vault", "vault_b": "use-vault"})
    assert out is small and cfg is None and hint == ""

    # Many deferred tools: activates without setting any env var.
    tools, servers = _build()
    extra = [_tool(f"ct_{i}") for i in range(10)]
    servers.update({t.name: "clinicaltrial" for t in extra})
    out, cfg, hint = ts.apply(tools + extra, servers)
    assert cfg is not None and ts.SEARCH_TOOL_NAME in [t.name for t in out]


def test_apply_below_threshold(monkeypatch):
    monkeypatch.setenv("TOOL_SEARCH_ENABLED", "1")
    monkeypatch.setenv("TOOL_SEARCH_MIN_DEFERRED", "999")
    tools, servers = _build()
    out, cfg, hint = ts.apply(tools, servers)
    assert out is tools and cfg is None and hint == ""


def test_apply_active(monkeypatch):
    monkeypatch.setenv("TOOL_SEARCH_ENABLED", "1")
    monkeypatch.setenv("TOOL_SEARCH_MIN_DEFERRED", "5")
    tools, servers = _build()
    out, cfg, hint = ts.apply(tools, servers)

    names = [t.name for t in out]
    assert ts.SEARCH_TOOL_NAME in names
    # ToolNode must be able to execute every original tool
    assert {t.name for t in tools} <= set(names)
    assert ts.SEARCH_TOOL_NAME in cfg["core"]
    assert "vault_read" in cfg["deferred"]
    assert "## Tool Search" in hint
    assert "use-vault (8)" in hint
    # upload_file_to_s3 is deferred, so the hint must tell the model to load it
    assert "upload_file_to_s3" in hint and "Download URL" in hint


def test_search_by_server_and_query(monkeypatch):
    monkeypatch.setenv("TOOL_SEARCH_ENABLED", "1")
    monkeypatch.setenv("TOOL_SEARCH_MIN_DEFERRED", "5")
    tools, servers = _build()
    out, cfg, _ = ts.apply(tools, servers)
    search = next(t for t in out if t.name == ts.SEARCH_TOOL_NAME)

    by_server = search.invoke({"server": "use-vault"})
    assert by_server.startswith(ts.LOADED_MARKER)
    assert "vault_read" in by_server and "vault_graph" in by_server

    by_query = search.invoke({"query": "append note"})
    first = by_query.splitlines()[0]
    assert "vault_append" in first

    none = search.invoke({"query": "zzzz-nothing"})
    assert none.splitlines()[0].strip() == ts.LOADED_MARKER
    assert "일치하는 tool이 없습니다" in none


def test_discovered_from_history_and_visible_order(monkeypatch):
    monkeypatch.setenv("TOOL_SEARCH_ENABLED", "1")
    monkeypatch.setenv("TOOL_SEARCH_MIN_DEFERRED", "5")
    tools, servers = _build()
    out, cfg, _ = ts.apply(tools, servers)

    msgs = [
        HumanMessage(content="hi"),
        AIMessage(content="", tool_calls=[{"name": "search_tools", "args": {}, "id": "1"}]),
        ToolMessage(
            content=f"{ts.LOADED_MARKER} vault_write, vault_read, not_deferred_tool\n- x",
            tool_call_id="1",
            name="search_tools",
        ),
        # Same text from another tool must not count.
        ToolMessage(content=f"{ts.LOADED_MARKER} vault_tree", tool_call_id="2", name="bash"),
    ]
    found = ts.discovered_from_messages(msgs, cfg["deferred"])
    assert found == ["vault_write", "vault_read"]

    visible = ts.visible_tools(out, cfg, found)
    vnames = [t.name for t in visible]
    assert vnames[-2:] == ["vault_write", "vault_read"]  # appended in discovery order
    assert "vault_tree" not in vnames and "view_image" not in vnames
    assert ts.SEARCH_TOOL_NAME in vnames

    # Loading more later only appends: the cached prefix stays stable.
    more = found + ["vault_tree"]
    assert [t.name for t in ts.visible_tools(out, cfg, more)][: len(vnames)] == vnames


def test_discovered_handles_list_content():
    msg = ToolMessage(
        content=[{"type": "text", "text": f"{ts.LOADED_MARKER} vault_read"}],
        tool_call_id="1",
        name="search_tools",
    )
    assert ts.discovered_from_messages([msg], ["vault_read"]) == ["vault_read"]


@pytest.mark.parametrize("query", ["날씨", "날씨를", "서울 날씨 알려줘", "weather를"])
def test_korean_query_matches_description(query):
    tool = _tool("get_weather", "도시의 날씨를 조회합니다. Get weather.")
    assert ts._score(tool, "korea-weather", ts._tokens(query)) > 0


def test_korean_compound_and_unrelated_words():
    tool = _tool("get_forecast", "기상청 단기예보를 조회합니다.")
    assert ts._score(tool, "korea-weather", ts._tokens("예보")) > 0
    assert ts._score(tool, "korea-weather", ts._tokens("주식 가격")) == 0


class _Captured(Exception):
    pass


def _capturing_client():
    """Real Bedrock client with dummy credentials that records instead of sending."""
    client = boto3.client(
        "bedrock-runtime",
        region_name="us-west-2",
        aws_access_key_id="test",
        aws_secret_access_key="test",
    )

    def capture(**kwargs):
        raise _Captured(kwargs)

    for method in ("converse", "invoke_model", "invoke_model_with_response_stream"):
        setattr(client, method, capture)
    return client


CACHE = {"type": "ephemeral", "ttl": "1h"}


def _send(cls, bound_tools, messages):
    """The request that LangChain would send to Bedrock."""
    model = cls(
        model_id="us.anthropic.claude-sonnet-5",
        region_name="us-west-2",
        client=_capturing_client(),
    )
    with pytest.raises(_Captured) as e:
        model.bind_tools(bound_tools).bind(cache_control=CACHE).invoke(messages)
    return e.value.args[0]


def _search_round(content):
    return [
        HumanMessage(content="hi"),
        AIMessage(content="", tool_calls=[{"name": "search_tools", "args": {}, "id": "toolu_1"}]),
        ToolMessage(content=content, tool_call_id="toolu_1", name="search_tools"),
    ]


def test_converse_cache_breakpoint_reaches_the_request():
    tools, _ = _build()
    cfg = {"core": ["execute_code", "bash", "grep"]}
    visible = ts.visible_tools(tools, cfg, ["vault_read"])
    marked = ts.with_cache_breakpoint(visible, cfg, CACHE)
    request = _send(
        ChatBedrockConverse, marked, [SystemMessage(content="sys"), HumanMessage(content="hi")]
    )

    sent = request["toolConfig"]["tools"]
    assert sent[2] == {"cachePoint": {"type": "default", "ttl": "1h"}}
    assert len(sent) == 5  # the library adds no second tools cache point
    assert request["system"][-1] == sent[2]


def test_native_tool_search_request():
    tools, _ = _build()
    cfg = {"core": ["execute_code", "bash"], "deferred": ["vault_read", "vault_tree"]}
    selected = [t for t in tools if t.name in cfg["core"] + cfg["deferred"]]
    history = _search_round(f"{ts.LOADED_MARKER} vault_read, deselected_tool\n- x")
    view = ts.as_tool_references(history, history, cfg)
    request = _send(ChatBedrock, ts.native_tools(selected + selected, cfg, CACHE), view)
    body = json.loads(request["body"])

    assert [(t["name"], t.get("defer_loading"), t.get("cache_control")) for t in body["tools"]] == [
        ("execute_code", None, None),
        ("bash", None, CACHE),
        ("vault_read", True, None),
        ("vault_tree", True, None),
    ]
    result = body["messages"][-1]["content"][0]
    assert result["content"] == [{"type": "tool_reference", "tool_name": "vault_read"}]
    assert isinstance(history[-1].content, str)  # State keeps the text form


def test_tool_references_survive_cleared_result_and_skip_empty_search():
    cfg = {"deferred": ["vault_read"]}
    history = _search_round(f"{ts.LOADED_MARKER} vault_read")
    cleared = [*history[:2], ToolMessage(content="[tool result cleared]", tool_call_id="toolu_1")]
    assert ts.as_tool_references(cleared, history, cfg)[-1].content[0]["tool_name"] == "vault_read"

    empty = _search_round(f"{ts.LOADED_MARKER} \nnothing matched")
    assert ts.as_tool_references(empty, empty, cfg)[-1].content == empty[-1].content
