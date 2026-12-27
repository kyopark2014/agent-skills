import asyncio, json, os, sys
import boto3, httpx
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from a2a.client import A2ACardResolver, ClientConfig, ClientFactory
from a2a.helpers import new_text_message
from a2a.types import GetTaskRequest, Role, SendMessageRequest, TaskState

def _config() -> dict:
    """config.json next to this file, or an empty dict."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


_CONFIG = _config()
REGION = os.environ.get("OPS_AGENT_REGION") or _CONFIG.get("ops_agent_region") or "us-east-1"
BASE = f"https://connect.aidevops.{REGION}.api.aws"
SPACE_ID = os.environ.get("OPS_AGENT_SPACE_ID") or _CONFIG.get("ops_agent_space_id") or ""


class SigV4(httpx.Auth):
    requires_request_body = True

    def auth_flow(self, request):
        creds = boto3.Session().get_credentials().get_frozen_credentials()
        signed = ("host", "content-type", "a2a-version", "x-agent-space-id")
        headers = {k: v for k, v in request.headers.items() if k.lower() in signed}
        aws = AWSRequest(method=request.method, url=str(request.url), data=request.content, headers=headers)
        SigV4Auth(creds, "aidevops", REGION).add_auth(aws)
        request.headers.update(dict(aws.headers))
        yield request


def text_of(task):
    return "\n".join(p.text for a in task.artifacts for p in a.parts if p.text)


async def ask(tenant: str, question: str, transport=None) -> str:
    headers = {"A2A-Version": "1.0"}
    token = os.environ.get("OPS_ACCESS_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    elif SPACE_ID:
        headers["X-Agent-Space-Id"] = SPACE_ID
    else:
        raise RuntimeError("Agent Space ID is not set: add ops_agent_space_id to config.json or set OPS_AGENT_SPACE_ID")
    async with httpx.AsyncClient(auth=None if token else SigV4(), headers=headers,
                                 timeout=300, transport=transport) as http:
        card = await A2ACardResolver(http, BASE).get_agent_card()
        # Agent Card에는 chat/investigation 인터페이스가 둘 있으므로 하나를 고른다
        chosen = [i for i in card.supported_interfaces if i.tenant == tenant]
        del card.supported_interfaces[:]
        card.supported_interfaces.extend(chosen)
        client = ClientFactory(ClientConfig(
            httpx_client=http, streaming=False,
            supported_protocol_bindings=["HTTP+JSON"])).create(card)

        request = SendMessageRequest(
            tenant=tenant, message=new_text_message(question, role=Role.ROLE_USER))
        task = None
        async for event in client.send_message(request):
            if event.HasField("task"):
                task = event.task
            elif event.HasField("message"):
                return "\n".join(p.text for p in event.message.parts)
        if task is None:
            raise RuntimeError("no task in response")

        # investigation은 WORKING으로 바로 돌아오므로 끝날 때까지 조회
        pending = (TaskState.TASK_STATE_SUBMITTED, TaskState.TASK_STATE_WORKING)
        for _ in range(40):  # 최대 약 20분
            if task.status.state not in pending:
                break
            await asyncio.sleep(30)
            task = await client.get_task(GetTaskRequest(tenant=tenant, id=task.id))
        if task.status.state != TaskState.TASK_STATE_COMPLETED:
            raise RuntimeError(TaskState.Name(task.status.state))
        return text_of(task)


if __name__ == "__main__":
    print(asyncio.run(ask(sys.argv[1], sys.argv[2])))
