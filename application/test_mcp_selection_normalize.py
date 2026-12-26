"""Saved MCP selections drop removed MCPs such as the old 'memory' server."""
from application import utils


def test_memory_is_dropped_from_saved_selection():
    assert utils._normalize_mcp_list(["tavily", "memory", "agent-gateway"]) == [
        "tavily",
        "agent-gateway",
    ]


def test_memory_match_ignores_case_and_whitespace():
    assert utils._normalize_mcp_list([" Memory ", "tavily"]) == ["tavily"]


def test_similar_names_are_kept():
    assert utils._normalize_mcp_list(["graph-memory-x", "memory-tool"]) == [
        "graph-memory-x",
        "memory-tool",
    ]
