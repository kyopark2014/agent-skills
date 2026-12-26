"""In-process ``recall_memory`` tool (replaces the memory stdio MCP server).

The stdio server cost ~30s of cold start because it was a separate Python process that
re-imported boto3 / bedrock_agentcore. As a LangChain tool it runs inside the agent
process, so there is no spawn and no remote hop.

Identity: the model supplies only ``action`` / ``query`` / ``memory_record_id`` /
``max_results`` / ``next_token``. The user is never a tool argument: it is read from the
request-scoped ContextVar that the authenticated invocation payload sets (see
``identity_tool_interceptor``), so a prompt injection cannot read another user's memory.
The namespace ownership checks in ``mcp_memory`` stay the isolation boundary.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Optional

from langchain_core.tools import tool

import identity_tool_interceptor
import mcp_memory

logger = logging.getLogger("memory-tool")

_DESCRIPTION = """Look up the user's long-term memories and profile BEFORE answering personal questions.

Call this tool whenever the answer depends on stored personal context, for example:
home/office address, commute, preferred transport, schedule, diet, brands,
or anything the user previously shared (Korean: 집, 회사, 통근, 선호, 주소, 프로필).

Do NOT guess personal facts. Prefer retrieve first; use list if retrieve is empty.

Actions:
- retrieve: Semantic search (recommended default).
    Example: action="retrieve", query="집 주소 회사 위치 통근 교통"
- list: Browse stored memory / profile records in the user namespace.
- get: Fetch one record by memory_record_id.

Args:
    action: One of "retrieve", "list", "get"
    query: Search text for retrieve (required for retrieve)
    memory_record_id: Required for get
    max_results: Result cap (default: 4)
    next_token: Optional pagination token

Returns:
    Dict with matching memory content or operation status
"""


@tool("recall_memory", description=_DESCRIPTION)
async def recall_memory(
    action: str,
    query: Optional[str] = None,
    memory_record_id: Optional[str] = None,
    max_results: Optional[int] = 4,
    next_token: Optional[str] = None,
) -> Dict[str, Any]:
    # Read the user here, in the task that runs the tool, before hopping to a thread.
    user_id = identity_tool_interceptor.get_current_user_id()
    return await asyncio.to_thread(
        mcp_memory.recall_memory,
        action,
        query,
        memory_record_id,
        max_results,
        next_token,
        user_id,
    )
