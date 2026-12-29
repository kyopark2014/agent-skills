"""Client-side tool search (deferred tool loading) for the LangGraph agent.

Why: every selected MCP server's tool schemas are bound to the model on every
call. With many servers selected that is tens of thousands of tokens. This
module keeps a small *core* set bound all the time and exposes the rest through
a ``search_tools`` tool. A tool the model finds is bound from the next model
call on.

On Bedrock InvokeModel with Claude, the API's own deferred loading is used
instead (``native_tools`` / ``as_tool_references``): the tools array never
changes, so loading a tool keeps the prompt cache.

Design (see tool-search.md), for the other model paths:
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
    }
)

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
    """Split ``tools`` into (core, deferred). Order is preserved.

    Only ``ALWAYS_CORE`` tools stay bound. Everything else is deferred, whatever its
    server, however small the server is, and whether or not it maps to a server.
    """
    core: list = []
    deferred: list = []
    for t in tools:
        if t.name in ALWAYS_CORE:
            core.append(t)
        else:
            deferred.append(t)
    return core, deferred


def _tokens(text: str) -> list[str]:
    # Latin and Hangul are split apart so that "s3에" yields "s3".
    return re.findall(r"[a-z0-9]+|[가-힣]+", (text or "").lower())


def _in_description(q: str, desc_tokens: set[str]) -> bool:
    """Exact word match; Hangul words also match on their first two syllables.

    Korean attaches particles and endings to the end of a word ("날씨를") and
    builds compounds ("단기예보"), so whole-word matching misses most queries.
    """
    if q in desc_tokens:
        return True
    if len(q) < 2 or not "가" <= q[0] <= "힣":
        return False
    return any(q[:2] in d for d in desc_tokens)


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
        if _in_description(q, desc_t):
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


def _loaded_names(msg) -> list[str]:
    """Names on the marker line of one ``search_tools`` result, else ``[]``."""
    if not isinstance(msg, ToolMessage):
        return []
    if getattr(msg, "name", None) not in (None, SEARCH_TOOL_NAME):
        return []
    content = msg.content
    if isinstance(content, list):
        content = "\n".join(
            str(c.get("text", "")) if isinstance(c, dict) else str(c) for c in content
        )
    if not isinstance(content, str):
        return []
    m = _MARKER_RE.search(content)
    if not m:
        return []
    return [n.strip() for n in m.group(1).split(",") if n.strip()]


def discovered_from_messages(messages: list, deferred_names) -> list[str]:
    """Names loaded by earlier ``search_tools`` calls, in first-seen order."""
    allowed = set(deferred_names)
    seen: list[str] = []
    for msg in messages or []:
        for name in _loaded_names(msg):
            if name in allowed and name not in seen:
                seen.append(name)
    return seen


def visible_tools(all_tools: list, ts_cfg: dict, discovered: list[str]) -> list:
    """Tools to bind: core (in original order), then discovered (in discovery order).

    Appending keeps the core definitions identical across turns. Loading a tool
    still changes the tools array, so see ``with_cache_breakpoint``.
    """
    core_names = set(ts_cfg["core"])
    by_name = {t.name: t for t in all_tools}
    out = [t for t in all_tools if t.name in core_names]
    for name in discovered:
        t = by_name.get(name)
        if t is not None and name not in core_names:
            out.append(t)
    return out


def with_cache_breakpoint(tools: list, ts_cfg: dict, cache_control: dict) -> list:
    """Converse only: copy of ``tools`` with a ``cachePoint`` inside the core.

    Loading a tool changes the tools array and so misses the later breakpoints.
    This one lets the core tool definitions still be read from the Claude cache.
    It goes before the last core tool (``search_tools``): on Bedrock, a breakpoint
    on the last tool of a request was not read back once more tools followed it.
    """
    core_names = set(ts_cfg["core"])
    end = sum(1 for t in tools if t.name in core_names) - 1
    if end < 1:
        return tools
    point = {"type": "default"}
    ttl = cache_control.get("ttl")
    if ttl and ttl != "5m":
        point["ttl"] = ttl
    return [*tools[:end], {"cachePoint": point}, *tools[end:]]


def native_tools(all_tools: list, ts_cfg: dict, cache_control: dict) -> list[dict]:
    """Every tool in Anthropic format, the deferred ones with ``defer_loading``.

    The list is the same on every call, so loading a tool does not touch the
    cached prefix. The breakpoint goes on the last tool that is not deferred.
    """
    from langchain_aws.function_calling import convert_to_anthropic_tool

    core_names = set(ts_cfg["core"])
    by_name = {t.name: t for t in all_tools}  # the API rejects duplicate names
    core = [dict(convert_to_anthropic_tool(t)) for n, t in by_name.items() if n in core_names]
    deferred = [
        {**convert_to_anthropic_tool(t), "defer_loading": True}
        for n, t in by_name.items()
        if n not in core_names
    ]
    if core:
        core[-1]["cache_control"] = dict(cache_control)
    return [*core, *deferred]


def as_tool_references(messages: list, history: list, ts_cfg: dict) -> list:
    """Model view in which ``search_tools`` results are ``tool_reference`` blocks.

    ``history`` is the unmodified State, so a result that was cleared or capped
    in ``messages`` still loads its tools. State itself keeps the text form,
    which the Converse path and ``discovered_from_messages`` read.
    """
    deferred = set(ts_cfg["deferred"])
    loaded = {}
    for msg in history:
        # A tool that is no longer selected must not be referenced (API error).
        names = [n for n in _loaded_names(msg) if n in deferred]
        if names:
            loaded[msg.tool_call_id] = names
    out = []
    for msg in messages:
        if isinstance(msg, ToolMessage) and msg.tool_call_id in loaded:
            refs = [{"type": "tool_reference", "tool_name": n} for n in loaded[msg.tool_call_id]]
            msg = ToolMessage(content=refs, tool_call_id=msg.tool_call_id)
        out.append(msg)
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
