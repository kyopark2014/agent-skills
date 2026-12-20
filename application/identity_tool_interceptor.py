"""Bind per-user MCP tool identity to the authenticated session.

The model controls tool arguments, so a prompt injection can make it pass any
``actor_id`` / ``user_id``. For tools that use that argument as the data owner
or ACL principal (wikis, vault, aws-context), always overwrite it with the user
id this process received from the authenticated web tier, and fail closed when
there is none.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("identity-interceptor")

_UNSET_USER_IDS = {"", "agent", "default"}

_current_user_id: str = ""


def set_current_user_id(user_id: str | None) -> None:
    """Called by chat.update() with the authenticated session user id."""
    global _current_user_id
    _current_user_id = (user_id or "").strip()


def get_current_user_id() -> str:
    return _current_user_id


_WIKI_TOOLS = {"recall_wiki", "save_to_wiki"}
_AWS_CONTEXT_TOOLS = {
    "context_search",
    "context_kb_retrieve",
    "context_agentic_retrieve",
}


def _is_wiki_tool(name: str) -> bool:
    return name in _WIKI_TOOLS or name.startswith("wiki_")


def _is_vault_tool(name: str) -> bool:
    return name.startswith("vault_")


def _is_aws_context_acl_tool(name: str) -> bool:
    return name in _AWS_CONTEXT_TOOLS


def _bind(arg_name: str, resolve=None):
    def sanitize(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        uid = get_current_user_id()
        if uid.lower() in _UNSET_USER_IDS:
            raise PermissionError(
                f"{tool_name}: no authenticated user for this request; refusing."
            )
        bound = (resolve(uid) if resolve else uid) or uid
        supplied = args.get(arg_name)
        if supplied and str(supplied).strip() != bound:
            logger.warning(
                "%s: overriding model-supplied %s=%r with session user",
                tool_name,
                arg_name,
                supplied,
            )
        return {**args, arg_name: bound}

    return sanitize


def register_identity_sanitizers(register, *, vault_actor=None, wiki_actor=None) -> None:
    """``vault_actor`` / ``wiki_actor`` map the session user to the actor id the
    deployment uses for that MCP server (e.g. a configured override)."""
    register(_is_wiki_tool, _bind("actor_id", wiki_actor))
    register(_is_vault_tool, _bind("actor_id", vault_actor))
    register(_is_aws_context_acl_tool, _bind("user_id"))
