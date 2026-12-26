"""Client-side tool search (deferred tool loading) for the LangGraph agent.

Why: every selected MCP server's tool schemas are bound to the model on every
call. With many servers selected that is tens of thousands of tokens. This
module keeps a small *core* set bound all the time and exposes the rest through
a ``search_tools`` tool. A tool the model finds is bound from the next model
call on.

Design (see tool-search.md):
- Execution is unchanged: ``ToolNode`` still holds *every* tool, so a call to a
  deferred tool never fails even if the model skipped the search.
- Only the set passed to ``bind_tools`` shrinks (``visible_tools``).
- Loaded tools are recovered from the conversation history (the marker line in
  ``search_tools`` results), so no graph State change is needed and it works
  with the checkpointer. State holds the uncompacted history, so compaction of
  the model view does not forget loaded tools.
- Enabled by default, but it only activates when enough tools are deferred
  (``TOOL_SEARCH_MIN_DEFERRED``, default 15), so small tool sets are unchanged.
  ``TOOL_SEARCH_ENABLED=0`` is the off switch.
"""

from __future__ import annotations

import logging
import os
import re
from collections import defaultdict

from langchain_core.messages import ToolMessage
from langchain_core.tools import StructuredTool

logger = logging.getLogger(__name__)

SEARCH_TOOL_NAME = "search_tools"
LOADED_MARKER = "LOADED_TOOLS:"
_MARKER_RE = re.compile(r"^\s*LOADED_TOOLS:[ \t]*(.*)$", re.MULTILINE)

# Always bound. Used in nearly every request, or named by system prompts.
ALWAYS_CORE = frozenset(
    {
        "execute_code",
        "bash",
        "write_file",
        "read_file",
        "grep",
        "get_skill_instructions",
        "get_current_time",
        "recall_memory",
        "tavily_web_search",
    }
)

# Deferred even if their server is small or they are built in.
FORCE_DEFER = frozenset(
    {
        "recall_wiki",
        "wiki_search",
        "websearch",
        "upload_file_to_s3",
        "view_image",
        "get_raw_text",
        "get_rendered_html",
        "get_markdown",
        "get_markdown_summary",
        # Largest AWS docs tool (~1.1k tokens); the model finds it via search_tools.
        "search_documentation",
    }
)

# Servers whose tools are listed by name in system-prompt guidance.
CORE_ALL_SERVERS = frozenset({"drive", "notion-remote"})

# A server with this many tools or fewer stays fully bound (no search round trip).
SMALL_SERVER_MAX = 4

DEFAULT_MIN_DEFERRED = 15
DEFAULT_SEARCH_LIMIT = 8
MAX_SERVER_LOAD = 25


def is_enabled() -> bool:
    return os.environ.get("TOOL_SEARCH_ENABLED", "1").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )


def min_deferred() -> int:
    try:
        return int(os.environ.get("TOOL_SEARCH_MIN_DEFERRED", DEFAULT_MIN_DEFERRED))
    except ValueError:
        return DEFAULT_MIN_DEFERRED


def _norm_server(name: str) -> str:
    return (name or "").strip().lower().replace("_", "-")


def partition(tools: list, tool_servers: dict[str, str]) -> tuple[list, list]:
    """Split ``tools`` into (core, deferred). Order is preserved."""
    per_server: dict[str, int] = defaultdict(int)
    for t in tools:
        server = tool_servers.get(t.name)
        if server:
            per_server[server] += 1

    core: list = []
    deferred: list = []
    for t in tools:
        name = t.name
        server = tool_servers.get(name)
        if name in FORCE_DEFER:
            deferred.append(t)
        elif name in ALWAYS_CORE:
            core.append(t)
        elif not server:
            # Built-ins, skills and anything unmapped stay bound (safe default).
            core.append(t)
        elif _norm_server(server) in CORE_ALL_SERVERS:
            core.append(t)
        elif per_server[server] <= SMALL_SERVER_MAX:
            core.append(t)
        else:
            deferred.append(t)
    return core, deferred


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9가-힣]+", (text or "").lower())


def _first_line(text: str, limit: int = 120) -> str:
    line = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
    return line if len(line) <= limit else line[: limit - 1] + "…"


def _arg_names(tool) -> list[str]:
    try:
        schema = tool.args or {}
        return [str(k) for k in schema.keys()]
    except Exception:
        return []


def _score(tool, server: str, query_tokens: list[str]) -> int:
    name_t = set(_tokens(tool.name))
    server_t = set(_tokens(server))
    desc_t = set(_tokens(tool.description or ""))
    arg_t = {tok for a in _arg_names(tool) for tok in _tokens(a)}
    score = 0
    for q in query_tokens:
        if q in name_t:
            score += 3
        elif any(q in n for n in name_t):
            score += 2
        if q in server_t:
            score += 2
        if q in arg_t:
            score += 1
        if q in desc_t:
            score += 1
    return score


def make_search_tool(deferred: list, tool_servers: dict[str, str]) -> StructuredTool:
    """Build the ``search_tools`` tool that closes over the deferred catalog."""
    servers = sorted(
        {tool_servers.get(t.name) or "builtin" for t in deferred}
    )

    def search_tools(query: str = "", server: str = "") -> str:
        """Load deferred tools so they can be called.

        Tools listed under "Tool Search" in the system prompt are not callable
        until loaded here. Use ``server`` to load a whole server (for example
        server="use-vault"), or ``query`` for keywords (tool name, purpose,
        argument names). Loaded tools can be called on the next step.

        Args:
            query: Keywords describing the tool you need.
            server: A server name from the catalog, or "builtin".
        """
        q_tokens = _tokens(query)
        want_server = _norm_server(server)

        def _server_of(t) -> str:
            return tool_servers.get(t.name) or "builtin"

        pool = deferred
        server_known = False
        if want_server:
            in_server = [t for t in deferred if _norm_server(_server_of(t)) == want_server]
            if in_server:
                pool = in_server
                server_known = True

        if not q_tokens and server_known:
            picked = pool[:MAX_SERVER_LOAD]
        elif q_tokens:
            scored = [(_score(t, _server_of(t), q_tokens), i, t) for i, t in enumerate(pool)]
            scored = [x for x in scored if x[0] > 0]
            scored.sort(key=lambda x: (-x[0], x[1]))
            picked = [t for _, _, t in scored[:DEFAULT_SEARCH_LIMIT]]
        else:
            picked = []

        names = [t.name for t in picked]
        lines = [f"{LOADED_MARKER} {', '.join(names)}"]
        if picked:
            lines.append("아래 tool을 다음 단계부터 호출할 수 있습니다.")
            for t in picked:
                lines.append(f"- {t.name} ({_server_of(t)}): {_first_line(t.description or '')}")
        else:
            hint = ", ".join(servers)
            lines.append(
                "일치하는 tool이 없습니다. query를 바꾸거나 server를 지정하세요. "
                f"지연 tool이 있는 서버: {hint}"
            )
        return "\n".join(lines)

    return StructuredTool.from_function(
        func=search_tools,
        name=SEARCH_TOOL_NAME,
        description=search_tools.__doc__,
    )


def discovered_from_messages(messages: list, deferred_names) -> list[str]:
    """Names loaded by earlier ``search_tools`` calls, in first-seen order."""
    allowed = set(deferred_names)
    seen: list[str] = []
    for msg in messages or []:
        if not isinstance(msg, ToolMessage):
            continue
        if getattr(msg, "name", None) not in (None, SEARCH_TOOL_NAME):
            continue
        content = msg.content
        if isinstance(content, list):
            content = "\n".join(
                str(c.get("text", "")) if isinstance(c, dict) else str(c) for c in content
            )
        if not isinstance(content, str):
            continue
        m = _MARKER_RE.search(content)
        if not m:
            continue
        for name in (n.strip() for n in m.group(1).split(",")):
            if name and name in allowed and name not in seen:
                seen.append(name)
    return seen


def visible_tools(all_tools: list, ts_cfg: dict, discovered: list[str]) -> list:
    """Tools to bind: core (in original order), then discovered (in discovery order).

    Appending discovered tools keeps the cached prompt prefix stable across turns.
    """
    core_names = set(ts_cfg["core"])
    by_name = {t.name: t for t in all_tools}
    out = [t for t in all_tools if t.name in core_names]
    for name in discovered:
        t = by_name.get(name)
        if t is not None and name not in core_names:
            out.append(t)
    return out


def catalog_hint(deferred: list, tool_servers: dict[str, str]) -> str:
    """System-prompt section listing what ``search_tools`` can load."""
    groups: dict[str, list[str]] = defaultdict(list)
    for t in deferred:
        groups[tool_servers.get(t.name) or "builtin"].append(t.name)
    lines = [
        "## Tool Search",
        "아래 tool은 context 절약을 위해 지연 로드됩니다. 사용하기 전에 "
        f'{SEARCH_TOOL_NAME}(server="서버명") 또는 {SEARCH_TOOL_NAME}(query="키워드")로 '
        "먼저 로드한 뒤 호출하세요. 로드한 tool은 이후 계속 사용할 수 있습니다.",
    ]
    for server in sorted(groups, key=lambda s: (s == "builtin", s)):
        names = groups[server]
        lines.append(f"- {server} ({len(names)}): {', '.join(names)}")
    if any(t.name == "upload_file_to_s3" for t in deferred):
        lines.append(
            "결과 파일을 만들었다면 upload_file_to_s3를 먼저 로드한 뒤 업로드하여 "
            "Download URL을 제공하세요."
        )
    return "\n".join(lines) + "\n"


def _serialized_chars(tools: list) -> int:
    try:
        import json

        from langchain_core.utils.function_calling import convert_to_openai_tool

        return sum(
            len(json.dumps(convert_to_openai_tool(t), ensure_ascii=False)) for t in tools
        )
    except Exception:
        return -1


def apply(tools: list, tool_servers: dict[str, str]):
    """Return ``(tools, ts_cfg, hint)``.

    ``ts_cfg`` is None (and ``tools`` unchanged) unless enabled and enough tools
    are deferred. When active, the ``search_tools`` tool is appended to ``tools``
    so ``ToolNode`` can execute it.
    """
    core, deferred = partition(tools, tool_servers)
    logger.info(
        "tool_search: total=%s core=%s deferred=%s (core≈%s chars, deferred≈%s chars)",
        len(tools),
        len(core),
        len(deferred),
        _serialized_chars(core),
        _serialized_chars(deferred),
    )
    if not is_enabled():
        return tools, None, ""
    if len(deferred) < min_deferred():
        logger.info(
            "tool_search: not activated (deferred=%s < %s)", len(deferred), min_deferred()
        )
        return tools, None, ""

    search_tool = make_search_tool(deferred, tool_servers)
    ts_cfg = {
        "core": [t.name for t in core] + [SEARCH_TOOL_NAME],
        "deferred": [t.name for t in deferred],
    }
    logger.info("tool_search: activated, deferred=%s", ts_cfg["deferred"])
    return [*tools, search_tool], ts_cfg, catalog_hint(deferred, tool_servers)
