import asyncio
import json

import httpx2
import pytest

import ops_agent_tool


@pytest.fixture
def server(monkeypatch):
    """Route the tool's HTTP calls to a fake A2A server and record them."""
    seen = []
    reply = {"status": 200, "body": {}}

    def handler(request):
        seen.append(request)
        return httpx2.Response(reply["status"], json=reply["body"])

    real_client = httpx2.AsyncClient
    monkeypatch.setattr(
        ops_agent_tool.httpx2,
        "AsyncClient",
        lambda **kw: real_client(transport=httpx2.MockTransport(handler), **{**kw, "auth": None}),
    )
    monkeypatch.setenv("OPS_AGENT_SPACE_ID", "space-1")
    monkeypatch.setenv("OPS_AGENT_REGION", "us-east-1")
    return seen, reply


def _task(state, text="", metadata=None):
    artifacts = [{"artifactId": "a", "parts": [{"text": text}], "metadata": metadata}] if text else []
    return {"id": "task-1", "status": {"state": state}, "artifacts": artifacts}


def test_chat_sends_a2a_message_and_returns_answer(server):
    seen, reply = server
    reply["body"] = {"task": _task("TASK_STATE_COMPLETED", "healthy")}
    out = asyncio.run(ops_agent_tool.ask_ops_agent.ainvoke({"question": "ok?", "task_id": "prev"}))
    assert out == {"task_id": "task-1", "state": "COMPLETED", "text": "healthy"}
    request = seen[0]
    assert str(request.url) == "https://connect.aidevops.us-east-1.api.aws/a2a/message:send"
    assert request.headers["A2A-Version"] == "1.0"
    assert request.headers["X-Agent-Space-Id"] == "space-1"
    body = json.loads(request.content)
    assert body["tenant"] == "chat"
    assert body["message"]["role"] == "ROLE_USER"
    assert body["message"]["taskId"] == "prev"


def test_investigation_start_and_poll(server):
    seen, reply = server
    reply["body"] = {"task": _task("TASK_STATE_WORKING")}
    out = asyncio.run(ops_agent_tool.start_ops_investigation.ainvoke({"description": "503"}))
    assert out["state"] == "WORKING"
    assert json.loads(seen[0].content)["tenant"] == "investigation"

    reply["body"] = _task("TASK_STATE_COMPLETED", "none", {"artifactAvailability": "UNAVAILABLE"})
    out = asyncio.run(ops_agent_tool.get_ops_investigation.ainvoke({"task_id": "task-1"}))
    assert out["result_available"] is False
    assert seen[1].url.path == "/a2a/tasks/task-1"
    assert seen[1].url.params["tenant"] == "investigation"


def test_http_error_is_returned_to_the_model(server):
    _, reply = server
    reply.update(status=401, body={"error": "nope"})
    out = asyncio.run(ops_agent_tool.ask_ops_agent.ainvoke({"question": "ok?"}))
    assert out["state"] == "ERROR"
    assert "401" in out["text"]


def test_task_id_cannot_change_the_path(server):
    seen, _ = server
    out = asyncio.run(ops_agent_tool.get_ops_investigation.ainvoke({"task_id": "../x"}))
    assert out["state"] == "ERROR"
    assert not seen


def test_tools_are_attached_only_when_configured(monkeypatch):
    monkeypatch.delenv("OPS_AGENT_SPACE_ID", raising=False)
    monkeypatch.setattr(ops_agent_tool.utils, "load_config", lambda: {})
    assert ops_agent_tool.get_ops_agent_tools() == []
    monkeypatch.setattr(ops_agent_tool.utils, "load_config", lambda: {"ops_agent_space_id": "s"})
    assert len(ops_agent_tool.get_ops_agent_tools()) == 3
