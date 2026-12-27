# A2A로 AWS Ops Agent 연결하기

agent-skills의 agent가 AWS Ops Agent(구 AWS DevOps Agent)에게 운영 질문과 인시던트 조사를 맡기는 방법입니다. 2026-12-27 기준입니다.

## A2A란

**A2A(Agent2Agent)** 는 서로 다른 agent가 HTTP로 일을 주고받는 공개 표준입니다. 상대가 어떤 프레임워크나 모델로 만들어졌는지 몰라도 됩니다.

| 구분 | MCP | A2A |
|---|---|---|
| 연결 대상 | agent ↔ tool·데이터 | agent ↔ agent |
| 상대 | 정해진 기능을 실행 | 스스로 판단해 작업을 수행 |
| 예 | "이 로그를 조회해" | "503 오류 원인을 조사해" |

| 개념 | 뜻 |
|---|---|
| Agent Card | agent의 소개서. 주소, 기능(skill), 인증 방식을 담으며 `/.well-known/agent-card.json`에서 조회 |
| Message | 주고받는 말. `messageId`, `role`, `parts`로 구성 |
| Task | 처리 중인 작업. ID와 상태(`SUBMITTED`, `WORKING`, `COMPLETED`, `FAILED` 등)를 가짐 |
| Artifact | Task의 결과물. 답변이 여기에 담김 |

Ops Agent는 **A2A 1.0**의 HTTP+JSON 방식만 받습니다. 0.3 형식(`message/send`, JSON-RPC 예제)은 그대로 쓸 수 없습니다.

## 연결 구조

```mermaid
flowchart LR
  U[사용자] --> A["agent-skills<br/>LangGraph agent"]
  A -- "tool 호출" --> T[ops_agent_tool.py]
  T -- "A2A 1.0 + SigV4" --> O["AWS Ops Agent<br/>Agent Space"]
  O --> R[AWS 계정의 리소스·로그]
```

## agent-skills에서 연결하기

### 1. 준비

- Ops Agent의 **Agent Space**가 있어야 합니다. 만드는 방법은 `aws-ops-agent` 저장소의 README를 참고하세요.
- 실행하는 AWS 자격 증명에 `aidevops:CreateChat`, `aidevops:SendMessage`(질문), `aidevops:CreateBacklogTask`, `aidevops:GetBacklogTask`(조사) 권한이 필요합니다. A2A 동작과의 정확한 대응표는 문서에서 찾지 못해 액션 설명으로 추정했습니다.

### 2. 설정

`application/config.json`에 추가하고 서버를 다시 시작합니다.

```json
"ops_agent_space_id": "<AGENT_SPACE_ID>",
"ops_agent_region": "us-east-1"
```

환경 변수 `OPS_AGENT_SPACE_ID`, `OPS_AGENT_REGION`도 됩니다. Space ID가 없으면 tool이 붙지 않습니다.

### 3. 사용

채팅에서 평소처럼 질문하면 agent가 필요할 때 tool을 호출합니다.

| 질문 예 | 호출되는 tool | 동작 |
|---|---|---|
| "service-for-agentic-work ECS가 정상이야?" | `ask_ops_agent` | 바로 답변 |
| "503 오류 원인을 조사해줘" | `start_ops_investigation` | 조사를 시작하고 `task_id` 반환 (5~8분) |
| "아까 조사 결과 알려줘" | `get_ops_investigation` | 상태와 결과 조회 |

코드는 [ops_agent_tool.py](application/ops_agent_tool.py), 연결 지점은 [langgraph_agent.py](application/langgraph_agent.py)의 `get_builtin_tools()`입니다.

### 4. tool 3개 설명

| tool | 입력 | A2A 요청 | tenant |
|---|---|---|---|
| `ask_ops_agent` | `question`, `task_id`(선택) | `POST /a2a/message:send` | `chat` |
| `start_ops_investigation` | `description` | `POST /a2a/message:send` | `investigation` |
| `get_ops_investigation` | `task_id` | `GET /a2a/tasks/{task_id}` | `investigation` |

세 tool은 같은 형식의 결과를 돌려줍니다.

| 필드 | 뜻 |
|---|---|
| `task_id` | 대화를 잇거나 조사를 다시 조회할 때 쓰는 ID |
| `state` | `COMPLETED`, `WORKING`, `SUBMITTED`, `FAILED`, `CANCELED`. 요청 자체가 실패하면 `ERROR` |
| `text` | 답변 본문. `ERROR`면 실패 원인 |
| `result_available` | 조사 결과가 준비되지 않았거나 없을 때만 `false`로 포함 |

`ERROR`일 때는 `task_id`가 없습니다.

#### `ask_ops_agent`: 바로 답을 받는 질문

리소스 상태, 로그, 비용, 아키텍처, 토폴로지를 묻습니다. 답이 올 때까지 기다리며 제한 시간은 300초입니다.

- `question`에는 리소스 이름, 리전, 시간 범위를 넣으세요. Ops Agent는 agent-skills의 대화 내용을 모릅니다.
- 같은 대화를 이으려면 이전 결과의 `task_id`를 넘깁니다. 생략하면 새 대화입니다.
- 읽기 전용 질문용입니다. 다만 코드가 변경 요청을 걸러내지는 않습니다.

```json
{"question": "us-west-2의 service-for-agentic-work ECS가 정상이야?"}
```

```json
{"task_id": "<id>", "state": "COMPLETED", "text": "service-for-agentic-work는 정상입니다. ..."}
```

#### `start_ops_investigation`: 근본 원인 조사 시작

장애를 조사해 달라고 할 때만 씁니다. 분석을 기다리지 않고 `task_id`를 바로 돌려줍니다.

- `description`에는 증상, 대상 리소스, 리전, 시작 시각을 넣으세요.
- 질문보다 비용이 크고 5~8분 걸립니다. 호출할 때마다 새 조사가 만들어지므로 반복해서 시작하지 마세요.

```json
{"description": "us-west-2의 service-for-agentic-work가 14:00 KST부터 503을 반환함"}
```

```json
{"task_id": "<id>", "state": "WORKING", "text": "{\"type\":\"investigation_started\", ...}"}
```

#### `get_ops_investigation`: 조사 결과 확인

`start_ops_investigation`이 돌려준 `task_id`로 상태와 결과를 조회합니다. 새 조사를 시작하지 않습니다.

- `state`가 `SUBMITTED`나 `WORKING`이면 아직 진행 중입니다. tool은 스스로 반복 조회하지 않으므로 잠시 뒤 다시 물어보세요.
- `COMPLETED`라도 `result_available: false`면 최종 결과가 없는 것입니다.
- `task_id`는 영문, 숫자, `-`, `_`만 허용합니다.

```json
{"task_id": "<id>"}
```

```json
{"task_id": "<id>", "state": "COMPLETED", "result_available": false,
 "text": "No final investigation result was written. Task state: TASK_STATE_COMPLETED."}
```

위 JSON의 ID와 답변 내용은 형식을 보여 주는 예시입니다.

## A2A 요청 형식

다른 agent에서 직접 호출할 때 필요한 내용입니다.

**주소:** `https://connect.aidevops.{region}.api.aws`

| 동작 | 메서드 / 경로 |
|---|---|
| Agent Card 조회 | `GET /.well-known/agent-card.json` |
| 메시지 전송 | `POST /a2a/message:send` |
| 스트리밍 전송 (chat) | `POST /a2a/message:stream` |
| Task 조회·목록 (investigation) | `GET /a2a/tasks/{id}?tenant=investigation`, `GET /a2a/tasks` |
| Task 취소·구독 (investigation) | `POST /a2a/tasks/{id}:cancel`, `:subscribe` |

**헤더**

| 헤더 | 값 |
|---|---|
| `A2A-Version` | `1.0` (필수) |
| `Authorization` | SigV4 서명(서비스 이름 `aidevops`) 또는 Bearer access token |
| `X-Agent-Space-Id` | SigV4일 때 필수 |

**본문**

```json
{
  "tenant": "chat",
  "message": {
    "messageId": "msg-0001",
    "role": "ROLE_USER",
    "parts": [{ "text": "service-for-agentic-work ECS가 정상인지 알려줘" }]
  }
}
```

- `tenant`는 `chat`(바로 답변) 또는 `investigation`(비동기 조사)입니다. 항상 지정하세요.
- 답변은 `task.artifacts[].parts[].text`에 있습니다.
- 대화를 이어가려면 받은 `task.id`를 `message.taskId`로 보냅니다.

### Bearer access token

SigV4 대신 쓸 수 있습니다. 토큰 하나는 Agent Space 하나에 고정되며 `X-Agent-Space-Id` 헤더는 무시됩니다. agent-skills의 tool은 SigV4만 지원합니다.

1. Ops Agent 콘솔 → Agent Space → **Configuration** → **Access tokens** → **Enable** (기본은 꺼짐)
2. Web App → **Settings** → **Access Tokens** → **Generate token**
3. scope는 메시지를 보내려면 `operate`, 조회만 하면 `read`
4. client type은 `agent`, 만료는 1~60일 (IP 허용 목록도 선택 가능)

토큰은 다시 볼 수 없으니 Secrets Manager 등에 보관하세요. 토큰을 교체(rotate)하면 이전 대화가 보이지 않습니다.

```bash
curl -X POST "https://connect.aidevops.us-east-1.api.aws/a2a/message:send" \
  -H "A2A-Version: 1.0" \
  -H "Authorization: Bearer $OPS_ACCESS_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"tenant":"chat","message":{"messageId":"msg-0001","role":"ROLE_USER","parts":[{"text":"ECS가 정상이야?"}]}}'
```

### 단독 Python 클라이언트

agent-skills 밖에서 시험할 때는 [ops_a2a.py](application/ops_a2a.py)를 씁니다. `a2a-sdk` 1.x를 사용하며, 이 패키지는 agent-skills의 `requirements.txt`에 없으므로 따로 설치합니다.

```bash
pip install "a2a-sdk>=1.4,<2" boto3 httpx

# SigV4는 application/config.json의 ops_agent_space_id를 읽음 (환경 변수 OPS_AGENT_SPACE_ID가 우선)
# export OPS_ACCESS_TOKEN=<token>            # Bearer를 쓰면 이것만 설정

python application/ops_a2a.py chat "ECS 서비스가 정상이야?"
python application/ops_a2a.py investigation "503 오류를 조사해줘"
```

SDK는 tenant를 경로에 넣어 `/a2a/chat/message:send`로 호출합니다. AWS 문서의 경로와 다르지만 채팅 요청이 처리됐습니다.

## 반대 방향: Ops Agent가 내 agent를 호출

내 agent를 A2A 서버로 공개하고 Ops Agent에 **Remote Agent**로 등록합니다. 인시던트 조사에서만 위임됩니다. agent-skills에는 아직 서버가 구현되어 있지 않으며, 코드는 아래 [예제 3](#예제-3-ops-agent가-호출할-a2a-서버-ecs_agentpy)을 참고하세요.

1. HTTPS로 A2A 서버와 Agent Card를 공개합니다. 인증은 API key, Bearer, OAuth Client Credentials, SigV4 중 하나입니다.
2. Ops Agent 콘솔 → **Capability Providers** → **Remote Agent** → **Register**
3. Agent Space → **Capabilities** → **Remote Agents** → **Add**

| 항목 | 조건 |
|---|---|
| 프로토콜 | A2A, `JSONRPC` 또는 `HTTP+JSON` |
| Agent Card | `name`, `description`, `supportedInterfaces`, `capabilities`, `skills` |
| 시간 제한 | 1분 동안 데이터가 없으면 연결 종료 |
| 동작 범위 | 조회 전용 권장 |

`description`과 `skills`는 Ops Agent가 어느 agent에게 맡길지 고르는 근거이므로 구체적으로 적으세요.

AgentCore Runtime에 올린 agent라면 다음을 따릅니다.

- A2A 서버는 컨테이너의 `0.0.0.0:9000/`에서 동작하며, `bedrock-agentcore[a2a-v1]`로 1.0 서버를 만듭니다.
- 등록할 때 인증은 SigV4(서비스 이름 `bedrock-agentcore`) 또는 OAuth를 씁니다.
- Agent Card URL: `https://bedrock-agentcore.{region}.amazonaws.com/runtimes/{URL 인코딩한 ARN}/invocations/.well-known/agent-card.json`

SigV4 인증은 공개 endpoint만 지원합니다. 사내망 agent는 API key, Bearer, OAuth 중 하나와 Private Connection을 씁니다.

## 구현 예제

### 예제 1. HTTP로 직접 호출하기 (`call_ops.py`)

SDK 없이 A2A 요청을 보내는 가장 작은 코드입니다. `pip install httpx boto3`만 있으면 됩니다.

```python
import asyncio
import os
import sys
import uuid

import boto3
import httpx
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

REGION = os.environ.get("OPS_AGENT_REGION", "us-east-1")
SPACE_ID = os.environ["OPS_AGENT_SPACE_ID"]


class SigV4(httpx.Auth):
    requires_request_body = True

    def auth_flow(self, request):
        credentials = boto3.Session().get_credentials().get_frozen_credentials()
        signed = ("host", "content-type", "a2a-version", "x-agent-space-id")
        headers = {k: v for k, v in request.headers.items() if k.lower() in signed}
        aws = AWSRequest(method=request.method, url=str(request.url),
                         data=request.content, headers=headers)
        SigV4Auth(credentials, "aidevops", REGION).add_auth(aws)
        request.headers.update(dict(aws.headers))
        yield request


def answer_of(task):
    return "\n".join(p["text"] for a in task.get("artifacts", [])
                     for p in a["parts"] if p.get("text"))


async def main(tenant, question, transport=None):
    async with httpx.AsyncClient(
        base_url=f"https://connect.aidevops.{REGION}.api.aws",
        headers={"A2A-Version": "1.0", "X-Agent-Space-Id": SPACE_ID},
        auth=SigV4(), timeout=300, transport=transport,
    ) as client:
        response = await client.post("/a2a/message:send", json={
            "tenant": tenant,
            "message": {"messageId": str(uuid.uuid4()), "role": "ROLE_USER",
                        "parts": [{"text": question}]},
        })
        response.raise_for_status()
        task = response.json()["task"]

        # investigation은 WORKING으로 먼저 돌아오므로 끝날 때까지 조회한다 (최대 약 20분)
        for _ in range(40):
            if task["status"]["state"] not in ("TASK_STATE_SUBMITTED", "TASK_STATE_WORKING"):
                break
            await asyncio.sleep(30)
            response = await client.get(f"/a2a/tasks/{task['id']}", params={"tenant": tenant})
            response.raise_for_status()
            task = response.json()

        print(task["status"]["state"], task["id"])
        print(answer_of(task))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], sys.argv[2]))
```

```bash
export OPS_AGENT_SPACE_ID=<AGENT_SPACE_ID>
python call_ops.py chat "service-for-agentic-work ECS가 정상이야?"
```

### 예제 2. agent-skills의 tool 사용하기

[ops_agent_tool.py](application/ops_agent_tool.py)의 핵심은 A2A 메시지를 만들어 보내는 부분입니다.

```python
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
```

[langgraph_agent.py](application/langgraph_agent.py)는 Space ID가 설정된 경우에만 tool을 붙입니다.

```python
from ops_agent_tool import get_ops_agent_tools  # empty unless configured

extra = list(WEB_FETCH_TOOLS) + get_ops_agent_tools()
```

LLM 없이 tool만 시험하려면 `application/`에서 다음을 실행합니다(`try_ops_tool.py`).

```python
import asyncio

from ops_agent_tool import ask_ops_agent


async def main():
    first = await ask_ops_agent.ainvoke({"question": "us-west-2의 ECS 서비스 목록을 알려줘"})
    print(first["state"], first["text"])
    if "task_id" not in first:
        return

    # task_id를 넘기면 같은 대화가 이어진다
    second = await ask_ops_agent.ainvoke(
        {"question": "그중 비정상인 것이 있어?", "task_id": first["task_id"]})
    print(second["state"], second["text"])


asyncio.run(main())
```

### 예제 3. Ops Agent가 호출할 A2A 서버 (`ecs_agent.py`)

ECS 서비스 상태를 조회해 알려 주는 조회 전용 agent입니다. `pip install "a2a-sdk[http-server]>=1.4,<2" uvicorn boto3`가 필요합니다. 인증은 `x-api-key` 헤더를 씁니다.

```python
import asyncio
import hmac
import os

import boto3
import uvicorn
from a2a.helpers import new_task_from_user_message
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill, Part
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

PUBLIC_URL = os.environ.get("PUBLIC_URL", "http://127.0.0.1:9000/")  # 등록할 때는 HTTPS 주소
API_KEY = os.environ["A2A_API_KEY"]
CLUSTER = os.environ.get("ECS_CLUSTER", "cluster-for-agentic-work")
SERVICE = os.environ.get("ECS_SERVICE", "service-for-agentic-work")
REGION = os.environ.get("ECS_REGION", "us-west-2")


def ecs_status() -> str:
    found = boto3.client("ecs", region_name=REGION).describe_services(
        cluster=CLUSTER, services=[SERVICE])["services"]
    if not found:
        return f"{SERVICE} not found in {CLUSTER}"
    s = found[0]
    events = "\n".join(e["message"] for e in s["events"][:3])
    return (f"{SERVICE}: status={s['status']} desired={s['desiredCount']} "
            f"running={s['runningCount']} pending={s['pendingCount']}\n{events}")


class EcsExecutor(AgentExecutor):
    async def execute(self, context: RequestContext, event_queue: EventQueue):
        task = context.current_task
        if task is None:
            task = new_task_from_user_message(context.message)
            await event_queue.enqueue_event(task)
        updater = TaskUpdater(event_queue, task.id, task.context_id)
        await updater.start_work()
        try:
            text = await asyncio.to_thread(ecs_status)
        except Exception as exc:
            await updater.failed(updater.new_agent_message([Part(text=type(exc).__name__)]))
            return
        await updater.add_artifact([Part(text=text)])
        await updater.complete()

    async def cancel(self, context: RequestContext, event_queue: EventQueue):
        await TaskUpdater(event_queue, context.task_id, context.context_id).cancel()


class ApiKey(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        given = request.headers.get("x-api-key", "")
        if not hmac.compare_digest(given.encode(), API_KEY.encode()):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await call_next(request)


card = AgentCard(
    name="agentic-work-ecs",
    description=f"Reports the current ECS state of {SERVICE}: task counts and recent events.",
    version="0.1.0",
    supported_interfaces=[AgentInterface(
        url=PUBLIC_URL, protocol_binding="JSONRPC", protocol_version="1.0")],
    capabilities=AgentCapabilities(streaming=True),
    default_input_modes=["text/plain"],
    default_output_modes=["text/plain"],
    skills=[AgentSkill(
        id="ecs-status", name="ECS service status",
        description=f"Read-only status check of the ECS service {SERVICE} in {REGION}.",
        tags=["ecs", "health"])],
)
handler = DefaultRequestHandler(
    agent_executor=EcsExecutor(), task_store=InMemoryTaskStore(), agent_card=card)
app = Starlette(
    routes=create_agent_card_routes(card) + create_jsonrpc_routes(handler, "/"),
    middleware=[Middleware(ApiKey)],
)

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=9000)
```

```bash
export A2A_API_KEY=$(openssl rand -hex 24)
python ecs_agent.py

# 다른 터미널 (같은 A2A_API_KEY 사용)
curl -s -X POST http://127.0.0.1:9000/ \
  -H "x-api-key: $A2A_API_KEY" -H "A2A-Version: 1.0" -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"SendMessage","params":{"message":{"messageId":"m1","role":"ROLE_USER","parts":[{"text":"ECS 상태 알려줘"}]}}}'
```

예제는 로컬(`127.0.0.1`)에서만 열립니다. Ops Agent에 등록하려면 앞단에 HTTPS(ALB 등)를 두고 `PUBLIC_URL`을 그 주소로 바꾼 뒤, 인증 방식에서 **API key**, 헤더 이름 `x-api-key`를 선택합니다.
모든 경로에 API key를 요구하므로, ALB health check는 401을 정상으로 처리하거나 인증 없는 health 경로를 따로 추가해야 합니다.

## 주의사항

- Ops Agent가 일한 시간에 따라 요금이 발생합니다. 호출을 반복하는 agent에는 횟수 제한을 두세요.
- 답변을 사람 확인 없이 자동 실행하지 마세요.
- 원격 서버 endpoint는 VPC endpoint policy를 지원하지 않습니다.
- 한 Agent Space의 대화와 Task는 다른 Space에서 보이지 않습니다.
- IDE나 CLI에서 쓰려면 같은 주소의 `/mcp`(MCP)를 사용합니다.
- 답변 앞에 agent의 중간 계획 문장이나 단계 제목이 섞일 수 있습니다.
- 조사가 `COMPLETED`여도 최종 결과가 없을 수 있습니다. tool은 이때 `result_available: false`를 반환합니다.

## 확인 수준

| 항목 | 상태 |
|---|---|
| Agent Card 조회, SigV4 인증 | 실제 호출로 확인 |
| `chat` 질문 | 별도 클라이언트(`a2a-sdk`)로 실제 확인. agent-skills tool로는 mock만 확인 |
| 조사 결과 조회 | agent-skills tool로 실제 확인 |
| 조사 시작 | mock만 확인 |
| 웹 UI에서의 동작, 컨테이너 배포 | 시험하지 않음 |
| Bearer token, 스트리밍, Remote Agent 등록 | 시험하지 않음 |
| 구현 예제 1, 2 | mock으로 실행 확인 |
| 구현 예제 3 (`ecs_agent.py`) | 로컬에서 실제 ECS 조회와 API key 거부(401) 확인. Ops Agent 등록은 시험하지 않음 |

## 실행 결과

아래와 같이 ask_ops_agent을 통해 A2A로 AWS Ops Agent를 호출할 수 있습니다.

<img width="854" height="629" alt="image" src="https://github.com/user-attachments/assets/0e3c5c7c-9cd0-4880-a664-21a903f5ecd5" />



## 참고

- [Ops Agent A2A server](https://docs.aws.amazon.com/devopsagent/latest/userguide/connecting-to-devops-agent-remote-servers-integrating-with-the-devops-agent-a2a-server.html)
- [Authentication and security](https://docs.aws.amazon.com/devopsagent/latest/userguide/connecting-to-devops-agent-remote-servers-authentication-and-security.html)
- [Ops Agent IAM permissions](https://docs.aws.amazon.com/devopsagent/latest/userguide/aws-devops-agent-security-devops-agent-iam-permissions.html)
- [AgentCore A2A protocol contract](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-a2a-protocol-contract.html)
- [Connecting Remote A2A Agents](https://docs.aws.amazon.com/devopsagent/latest/userguide/configuring-integrations-and-knowledge-connecting-remote-a2a-agents.html)
- [A2A Specification](https://a2a-protocol.org/latest/specification/)
