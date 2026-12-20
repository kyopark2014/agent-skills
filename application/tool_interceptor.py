"""Common MCP tool argument interceptors.

Apply registered sanitizers before tool invoke. Tool-specific rules live in
their own modules and register via ``register_tool_arg_sanitizer``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

logger = logging.getLogger("tool-interceptor")

ToolArgSanitizer = Callable[[str, dict[str, Any]], dict[str, Any]]
ToolNameMatcher = Callable[[str], bool]

_SANITIZERS: list[tuple[ToolNameMatcher, ToolArgSanitizer]] = []


def register_tool_arg_sanitizer(
    match: ToolNameMatcher,
    sanitize: ToolArgSanitizer,
) -> None:
    """Register a sanitizer applied when ``match(tool_name)`` is true."""
    _SANITIZERS.append((match, sanitize))


def sanitize_tool_args(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Run all matching sanitizers in registration order."""
    sanitized = args
    for match, sanitize in _SANITIZERS:
        if match(tool_name):
            sanitized = sanitize(tool_name, sanitized)
    return sanitized


def _sanitize_input(name: str, input: Any) -> Any:
    """Sanitize tool arguments for both invocation shapes.

    LangGraph ``ToolNode`` calls ``tool.ainvoke({"name", "args", "id",
    "type": "tool_call"})``; direct callers pass the bare argument dict. The
    sanitizers must see the arguments in both cases.
    """
    if not isinstance(input, dict):
        return input
    if input.get("type") == "tool_call" and isinstance(input.get("args"), dict):
        return {**input, "args": sanitize_tool_args(name, input["args"])}
    return sanitize_tool_args(name, input)


def wrap_mcp_tools(tools: list) -> list:
    """Wrap tools so registered sanitizers run before invoke/ainvoke.

    Tools with no matching sanitizer are returned unchanged. StructuredTool
    (Pydantic) rejects plain ``tool.ainvoke = ...``, so ``object.__setattr__``
    is used and the unwrapped tool is kept if patching fails.
    """
    if not _SANITIZERS:
        return tools

    wrapped: list = []
    for tool in tools:
        name = getattr(tool, "name", "") or ""
        if not any(match(name) for match, _ in _SANITIZERS):
            wrapped.append(tool)
            continue

        original_ainvoke = tool.ainvoke
        original_invoke = tool.invoke

        async def ainvoke(
            input,
            config=None,
            *,
            _name=name,
            _orig=original_ainvoke,
            **kwargs,
        ):
            input = _sanitize_input(_name, input)
            return await _orig(input, config=config, **kwargs)

        def invoke(
            input,
            config=None,
            *,
            _name=name,
            _orig=original_invoke,
            **kwargs,
        ):
            input = _sanitize_input(_name, input)
            return _orig(input, config=config, **kwargs)

        try:
            object.__setattr__(tool, "ainvoke", ainvoke)
            object.__setattr__(tool, "invoke", invoke)
        except Exception as e:
            logger.warning(
                "tool interceptor wrap skipped for %s (%s); using unwrapped tool",
                name,
                e,
            )
        wrapped.append(tool)
    return wrapped


def _register_builtin_sanitizers() -> None:
    from identity_tool_interceptor import register_identity_sanitizers

    def _vault_actor(uid: str) -> str:
        # Honor the deployment's configured vault owner (use_vault_actor_id).
        try:
            from application import mcp_apps_host

            return mcp_apps_host.resolve_vault_actor_id(uid)
        except Exception:
            return uid

    def _wiki_actor(uid: str) -> str:
        try:
            from application import mcp_apps_host

            return mcp_apps_host.resolve_knowledge_wiki_actor_id(uid)
        except Exception:
            return uid

    register_identity_sanitizers(
        register_tool_arg_sanitizer,
        vault_actor=_vault_actor,
        wiki_actor=_wiki_actor,
    )


_register_builtin_sanitizers()
