"""In-process tools that call AWS Ops Agent over A2A 1.0 (HTTP+JSON, SigV4).

The tools are attached only when an Agent Space is configured, either with
``ops_agent_space_id`` in config.json or the ``OPS_AGENT_SPACE_ID`` env var.
The Space region comes from ``ops_agent_region`` / ``OPS_AGENT_REGION``
(default us-east-1). Ops Agent bills for the time it works on a request.
"""
from __future__ import annotations

import logging
import os
import re
import uuid

import httpx2
from langchain_core.tools import tool

import utils
from agentcore_sigv4_auth import AgentCoreSigV4Auth

logger = logging.getLogger("ops_agent_tool")

_TIMEOUT = 300
_TASK_ID = re.compile(r"[A-Za-z0-9_-]+")


def _settings() -> tuple[str, str]:
    """Return ``(agent_space_id, region)``; the space id is empty when unset."""
    config = utils.load_config()
    space_id = os.environ.get("OPS_AGENT_SPACE_ID") or config.get("ops_agent_space_id") or ""
    region = os.environ.get("OPS_AGENT_REGION") or config.get("ops_agent_region") or "us-east-1"
    return space_id, region


async def _request(method: str, path: str, **kwargs) -> dict:
    space_id, region = _settings()
    async with httpx2.AsyncClient(
        base_url=f"https://connect.aidevops.{region}.api.aws",
        auth=AgentCoreSigV4Auth(region, service="aidevops"),
        headers={"A2A-Version": "1.0", "X-Agent-Space-Id": space_id},
        timeout=_TIMEOUT,
    ) as client:
        response = await client.request(method, path, **kwargs)
    if response.status_code >= 400:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:500]}")
    return response.json()


async def _send(tenant: str, text: str, task_id: str = "") -> dict:
    message = {
        "messageId": str(uuid.uuid4()),
        "role": "ROLE_USER",
        "parts": [{"text": text}],
    }
    if task_id:
        message["taskId"] = task_id
    body = await _request("POST", "/a2a/message:send", json={"tenant": tenant, "message": message})
    return body["task"]


def _result(task: dict) -> dict:
    """Reduce an A2A task to what the model needs."""
    result = {"task_id": task["id"], "state": task["status"]["state"].removeprefix("TASK_STATE_")}
    texts = []
    for artifact in task.get("artifacts", []):
        # A finished investigation can carry a placeholder instead of a result.
        if (artifact.get("metadata") or {}).get("artifactAvailability") == "UNAVAILABLE":
            result["result_available"] = False
        texts += [part["text"] for part in artifact.get("parts", []) if part.get("text")]
    result["text"] = "\n".join(texts)
    return result


def _error(exc: Exception) -> dict:
    logger.warning("Ops Agent request failed: %s", exc)
    return {"state": "ERROR", "text": f"Ops Agent request failed: {exc}"}


@tool
async def ask_ops_agent(question: str, task_id: str = "") -> dict:
    """Ask AWS Ops Agent about this AWS account: resource health, logs, cost, architecture, topology.

    Use for read-only operational questions; the answer usually takes under a few minutes.
    For root cause analysis of an incident use start_ops_investigation instead.
    The returned text may include the agent's intermediate step notes before the answer.

    Args:
        question: A self-contained question naming the resource, region and time range.
        task_id: task_id from a previous answer, to continue that conversation.
    """
    try:
        return _result(await _send("chat", question, task_id))
    except Exception as exc:
        return _error(exc)


@tool
async def start_ops_investigation(description: str) -> dict:
    """Start an AWS Ops Agent root cause investigation of an incident.

    Use only when the user asks to investigate a failure. It costs more than a question and
    returns at once with a task_id; the analysis takes several minutes. Tell the user the
    task_id, then read the outcome with get_ops_investigation. Do not start it twice.

    Args:
        description: Symptom, affected resource, region and when it started.
    """
    try:
        return _result(await _send("investigation", description))
    except Exception as exc:
        return _error(exc)


@tool
async def get_ops_investigation(task_id: str) -> dict:
    """Get the state and result of an AWS Ops Agent investigation.

    While state is SUBMITTED or WORKING the analysis is still running; report that to the
    user instead of calling this repeatedly.

    Args:
        task_id: task_id returned by start_ops_investigation.
    """
    if not _TASK_ID.fullmatch(task_id):
        return {"state": "ERROR", "text": "Invalid task_id."}
    try:
        task = await _request("GET", f"/a2a/tasks/{task_id}", params={"tenant": "investigation"})
        return _result(task)
    except Exception as exc:
        return _error(exc)


def get_ops_agent_tools() -> list:
    """Return the Ops Agent tools, or an empty list when no Agent Space is configured."""
    if not _settings()[0]:
        return []
    return [ask_ops_agent, start_ops_investigation, get_ops_investigation]
