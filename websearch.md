# Web Search 구현

agent-skills의 Agent는 학습 데이터 이후의 최신 정보를 얻기 위해 여러 웹 검색 수단을 사용합니다. 기본 검색은 IAM으로 인증하는 **Amazon Bedrock AgentCore Web Search**이고, 합성 답변이나 최근 뉴스 검색이 필요하면 **Tavily**를 함께 쓸 수 있습니다. 검색 결과의 URL 본문은 항상 연결된 **web_fetch** 도구로 읽습니다. 브라우저 기반 검색과 특정 분야 전용 검색 도구도 제공합니다.

## 개요

| 방식 | 선택 방법 | 연결 방식 | 인증 | 출력 | 용도 |
|------|-----------|-----------|------|------|------|
| [AgentCore Web Search](#agentcore-web-search) (Gateway) | MCP `websearch` | Streamable HTTP + SigV4 | IAM | 검색 결과 목록 | 기본 웹 검색 |
| AgentCore Web Search (직접 호출) | 미연동 | AWS SDK·CLI | IAM | 검색 결과 목록 | 코드에서 Gateway 없이 호출 |
| [Tavily](#tavily) | MCP `tavily` / Skill `tavily-search` | stdio MCP / Python 스크립트 | API Key | 검색 결과, 합성 답변, 뉴스 | 리서치, 팩트체크, 최근 뉴스 |
| [web_fetch](#web_fetch-본문-가져오기) | 항상 연결 | in-process 도구 | 없음 | 원문, HTML, Markdown | 특정 URL의 본문 읽기 |
| [브라우저 검색](#브라우저-기반-검색) | MCP `browser-use` | stdio MCP + 실제 브라우저 | 없음 | 제목, URL, 스니펫 | Google·Bing·Naver 검색 결과 확인 |
| [분야별 검색](#분야별-검색-도구) | MCP 또는 Skill | stdio / AgentCore Runtime | 도구별 상이 | 도구별 상이 | AWS 문서, 논문, 임상시험, 여론 동향 |

```mermaid
flowchart LR
  AG["Agent (chat.py)"]
  AG -->|websearch| GW["AgentCore Gateway"] --> AC["AgentCore Web Search"]
  AG -->|tavily| TM["mcp_server_tavily.py"] --> TV["Tavily API"]
  AG -->|tavily-search skill| TS["skills/tavily-search/scripts/search.py"] --> TV
  AG -->|builtin| WF["web_fetch_tools.py"] --> WEB["웹 페이지"]
  AG -->|browser-use| BU["mcp_server_brower_use.py"] --> SE["Google / Bing / Naver"]
  AG --> DM["분야별 검색 도구"]
```

- 선택 가능한 MCP는 [application/mcp.list](./application/mcp.list), Skill은 [application/skills.list](./application/skills.list)에 정의되어 있습니다.
- `websearch`와 `tavily`를 함께 선택하면 [chat.py](./application/chat.py)의 `append_tool_guidance_to_prompt()`가 두 도구를 병렬로 조회하라는 안내를 프롬프트에 추가합니다.
- 일반적으로 검색 도구로 출처를 찾고, 발췌만으로 부족할 때 `get_markdown`이나 `get_markdown_summary`로 본문을 가져옵니다. JavaScript 렌더링이나 상호작용이 필요한 페이지에는 [Browser Use](./browser-use.md)를 사용합니다.

## AgentCore Web Search

Amazon Bedrock AgentCore Web Search는 Amazon이 직접 운영하는 웹 인덱스에서 순위가 매겨진 검색 결과를 반환합니다. 쿼리는 AWS 내부에서 처리됩니다. 사용 방법은 두 가지입니다.

- [Gateway MCP 활용](#gateway-mcp-활용) — AgentCore Gateway에 `web-search` 커넥터를 연결해 MCP 도구로 호출 (2026년 6월 GA). **현재 agent-skills가 사용하는 방식**
- [직접 호출](#직접-호출) — Gateway 없이 AWS SDK·CLI로 `InvokeWebSearch` API 호출 (2026년 11월 10일 GA). agent-skills 코드에는 아직 연동되지 않음

### 두 방식 비교

| 항목 | Gateway MCP 활용 | 직접 호출 |
|------|------------------|-----------|
| 호출 방식 | Gateway MCP 엔드포인트에 `tools/call` | data plane 엔드포인트에 `InvokeWebSearch` |
| 사전 리소스 | Gateway, Target, Gateway 서비스 역할 | 없음 |
| 호출자 인증 | IAM 또는 JWT | IAM |
| 검색어 필드 | `query` (최대 200자) | `searchQuery` (1~200자) |
| `maxResults` | 1~25, 기본 10 | 1~25, 기본 25 |
| 게시일 필터 | `from` / `to` | `publishedAfter` / `publishedBefore` |
| 시간 없는 종료일 | 해당 일자 전체 포함 | 해당 일자 시작 시각(00:00 UTC) |
| 도메인 필터 | 요청 단위 + Target 단위 | 요청 단위 |
| 국가별 결과(`userLocation.country`) | 커넥터 `1.3.1` 이상 | 지원 (Boto3 1.44.11 이상) |
| 응답 게시일 필드 | `publishedDate` | `publishedAt` |
| 추가 리전 | `eu-central-1`, `ap-southeast-1`, `us-gov-west-1` | — |
| 적합한 용도 | 여러 에이전트·도구가 공유하는 MCP 엔드포인트, 중앙 정책 | 애플리케이션, 직접 작성한 에이전트 루프, 데이터 파이프라인 |

### 리전, 요금, 이용 조건

**공통 리전:** `us-east-1`, `us-east-2`, `us-west-2`, `eu-west-1`, `ap-northeast-1`, `ap-southeast-2`

**요금:** 매월 처음 5,000건은 무료이고, 이후 1,000건당 $7입니다. 무료 한도는 자동 적용되며 두 방식, GovCloud를 제외한 전체 리전, 같은 AWS Organization의 모든 계정이 공유합니다. 매월 1일(UTC)에 초기화되고 남은 분량은 이월되지 않습니다. 한도를 넘으면 중단 없이 표준 요금이 부과됩니다. Gateway MCP 방식에는 Gateway 호출 요금(1,000건당 $0.005)이 추가됩니다. ([AgentCore 요금](https://aws.amazon.com/bedrock/agentcore/pricing/))

**이용 조건:** 검색 결과를 사용한 출력을 최종 사용자에게 보여줄 때는 함께 제공된 출처와 링크를 유지하고 표시해야 합니다. 결과 콘텐츠의 대량 추출·저장·복제와 경쟁 인덱스·데이터베이스 구축은 금지됩니다.

### Gateway MCP 활용

agent-skills는 **Amazon Bedrock AgentCore Gateway**(`agent-gateway`)의 관리형 Web Search 커넥터를 MCP 도구 `websearch`로 연결합니다. Gateway 인프라는 [installer.py](./installer.py)로 자동 생성하거나, 이미 존재하는 Gateway를 재사용할 수 있습니다. Application 레이어([mcp_config.py](./application/mcp_config.py), [langgraph_agent.py](./application/langgraph_agent.py))는 Gateway URL을 런타임에 조회해 SigV4로 MCP에 연결합니다.

SigV4 인증 구현의 공통 패턴은 [agentcore-IAM.md](./agentcore-IAM.md)도 참조하세요.

#### Web Search Tool 커넥터 개요

[Web Search Tool](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-target-connector-web-search-tool.html)은 Gateway에 Target으로 추가하는 관리형 커넥터입니다. 스키마 관리, 엔드포인트 해석, 백엔드 인증은 Gateway가 처리합니다.

1. Gateway에 `connectorId: "web-search"` Target을 추가합니다.
2. 에이전트가 `tools/list`로 `WebSearch` 도구를 찾습니다. 실제 도구 이름은 `<target-name>___WebSearch` 형식이며, agent-skills에서는 `websearch___WebSearch`입니다.
3. 에이전트가 `tools/call`로 검색하면 Gateway가 서비스 역할로 AWS 내부 백엔드를 호출합니다.
4. 결과는 텍스트와 구조화 JSON(`structuredContent`)으로 반환되며, `text`(필수), `url`, `title`, `publishedDate`를 포함합니다.

##### 입력 필드

| 필드 | 필수 | 설명 |
|------|------|------|
| `query` | O | 검색어, 최대 200자 |
| `maxResults` | X | 1~25, 기본 10 |
| `filters.domainFilter.include` / `exclude` | X | 포함·제외할 도메인, 목록당 최대 100개 (`1.2.0`+) |
| `filters.publishedDateFilter.from` / `to` | X | 게시일 범위, 경계 포함, ISO-8601 UTC (`1.2.0`+) |
| `userLocation.country` | X | ISO 3166-1 alpha-2 국가 코드, 예: `KR` (`1.3.1`+) |

```json
{
  "jsonrpc": "2.0",
  "id": "1",
  "method": "tools/call",
  "params": {
    "name": "websearch___WebSearch",
    "arguments": {
      "query": "Amazon Bedrock AgentCore release announcements",
      "maxResults": 5,
      "filters": {
        "domainFilter": {"include": ["aws.amazon.com"]},
        "publishedDateFilter": {"from": "2026-11-01T00:00:00Z"}
      }
    }
  }
}
```

##### 커넥터 버전

| 버전 | 출시일 | 주요 변경 |
|------|--------|-----------|
| `1.1.0` | 2026-06-15 | `structuredContent`, `publishedDate` 추가 |
| `1.2.0` | 2026-07-20 | 요청 단위 도메인·게시일 필터, Target 단위 포함 목록 |
| `1.3.0` (기본) | 2026-10-19 | MCP 도구 annotation(`readOnlyHint`, `openWorldHint`) 추가 |
| `1.3.1` | 2026-11-18 | `userLocation.country` 추가, Target 단위 도메인 목록을 각 500개로 확대 (`eu-west-1` 제외 목록은 400개, GovCloud 미지원) |

[installer.py](./installer.py)는 `source.version`을 지정하지 않으므로 새 Target은 생성 시점의 기본 버전을 사용합니다. 기존 Target은 기본 버전이 바뀌어도 원래 버전을 유지합니다. `1.2.0` 이전에 만든 Target에서 요청 단위 필터를 쓰거나 `userLocation`을 쓰려면 [`UpdateGatewayTarget`](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-target-connector-versions.html)으로 버전을 올립니다.

```bash
# 현재 버전 확인
aws bedrock-agentcore-control get-gateway-target \
  --region us-west-2 --gateway-identifier <GATEWAY_ID> --target-id <TARGET_ID> \
  --query "targetConfiguration.mcp.connector.source"

# 1.3.1로 변경 (기존 Target 단위 필터가 있으면 parameterValues에 다시 포함)
aws bedrock-agentcore-control update-gateway-target \
  --region us-west-2 --gateway-identifier <GATEWAY_ID> --target-id <TARGET_ID> \
  --name websearch \
  --description "Managed Web Search connector for agent-skills" \
  --target-configuration '{"mcp":{"connector":{
    "source":{"connectorId":"web-search","version":"1.3.1"},
    "configurations":[{"name":"WebSearch","parameterValues":{}}]}}}' \
  --credential-provider-configurations '[{"credentialProviderType":"GATEWAY_IAM_ROLE"}]'
```

##### Target 단위 도메인 필터

관리자는 Target의 `parameterValues.domainFilter`에 `include`·`exclude` 목록을 지정할 수 있습니다. 이 목록은 모든 요청에 적용되고 에이전트에게 노출되지 않으며, 요청 단위 필터로 완화할 수 없습니다.

```json
"parameterValues": {
  "domainFilter": {
    "include": ["example.com", "example.org"],
    "exclude": ["ads.example.com"]
  }
}
```

- 어느 한쪽 `exclude`에라도 있는 도메인은 제외됩니다.
- 양쪽에 `include`가 있으면 교집합만 남습니다. 비교할 때는 도메인 이름이 정확히 일치해야 하며(대소문자 무시), 교집합이 없으면 검증 오류가 납니다.

##### 다른 클라이언트에서 사용

- **AgentCore harness:** Gateway를 `agentcore_gateway` 도구로 연결합니다. harness 실행 역할에 `bedrock-agentcore:InvokeGateway`가 필요합니다.
- **Claude:** Amazon Cognito 등 OIDC 공급자로 JWT 인증(`CUSTOM_JWT`)을 구성한 Gateway를 커스텀 커넥터로 등록합니다. 커넥터 `1.3.0` 이상이 필요합니다.
- **Web Answer:** 검색 결과 목록 대신 출처가 포함된 완성 답변이 필요하면 Gateway의 [Web Answer 커넥터](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-add-target-api-target-config.html)를 사용합니다 (`us-east-1`, 1,000건당 $10).

#### 사전 준비

##### 권장: installer로 Gateway 생성

```bash
cd agent-skills
python3 installer.py
```

installer 실행 주체(IAM 사용자·역할)에는 최소 다음 권한이 필요합니다.

| API | 용도 |
|-----|------|
| `bedrock-agentcore-control:CreateGateway`, `CreateGatewayTarget`, `ListGateways`, `GetGateway`, `SynchronizeGatewayTargets` | Gateway·Target 생성 (installer, `us-west-2`) |
| `iam:CreateRole`, `PutRolePolicy`, `AttachRolePolicy` | Gateway 서비스 역할 |
| `bedrock-agentcore:InvokeGateway`, `bedrock-agentcore:InvokeWebSearch` | Agent 런타임에서 MCP 호출 |
| `bedrock-agentcore-control:ListGateways`, `GetGateway` | URL 조회 ([mcp_config.py](./application/mcp_config.py)) |

##### 대안: 기존 Gateway 재사용

다른 프로젝트 installer로 이미 `agent-gateway`(`us-west-2`)가 있으면 agent-skills installer를 실행하지 않아도 됩니다. Application은 API로 Gateway URL을 조회하므로 config에 websearch 필드가 없어도 동작합니다.

수동 생성이 필요한 경우 AWS 콘솔 또는 `bedrock-agentcore-control` API로 Gateway + `web-search` 커넥터 target을 `us-west-2`에 구성합니다.

`aws configure`로 credential을 설정한 뒤 Agent를 실행합니다.

#### 인프라 배포 (installer.py)

[installer.py](./installer.py)는 OpenSearch·Knowledge Base·S3·CloudFront·IAM과 함께 **AgentCore Web Search Gateway**를 `us-west-2`에 프로비저닝합니다. Gateway는 애플리케이션과 동일한 리전(`us-west-2`)에 생성됩니다.

```mermaid
flowchart TB
  INS["installer.py"]

  subgraph Step3["[3/9] IAM + AgentCore (us-west-2)"]
    MEM["role-agentcore-memory-for-agent-skills-us-west-2"]
    ROLE["role-agentcore-agent-gateway-for-agent-skills"]
    GW["Gateway\nagent-gateway\nprotocol: MCP, authorizer: AWS_IAM"]
    TGT["Target\nwebsearch\nconnector: web-search"]
  end

  CFG["application/config.json\nagentcore_websearch_gateway_*"]
  RUN["로컬 실행\n./run_local.sh (uvicorn :8501)"]

  INS --> MEM
  INS --> ROLE
  ROLE --> GW
  GW --> TGT
  TGT --> CFG
  CFG --> RUN
```

##### installer가 생성하는 websearch 리소스

| 리소스 | 이름/값 | 리전 | 설명 |
|--------|---------|------|------|
| IAM 역할 | `role-agentcore-agent-gateway-for-agent-skills` | 글로벌 | Gateway 서비스 역할 (`bedrock-agentcore.amazonaws.com`) |
| Gateway | `agent-gateway` | `us-west-2` | MCP 프로토콜, `AWS_IAM` 인증 |
| Gateway Target | `websearch` | `us-west-2` | 관리형 커넥터 `web-search` (`GATEWAY_IAM_ROLE`) |
| IAM 정책 | `agentcore-agent-gateway-policy-for-agent-skills` | — | `InvokeGateway`, `InvokeWebSearch` |

Gateway IAM 역할 정책은 다음을 허용합니다.

- `bedrock-agentcore:InvokeGateway` — 계정 내 Gateway MCP 엔드포인트
- `bedrock-agentcore:InvokeWebSearch` — `arn:aws:bedrock-agentcore:us-west-2:aws:tool/web-search.v1`

로컬 실행 환경의 AWS credential(프로파일 등)이 Gateway 호출 권한을 가져야 합니다. `bedrock-agentcore:*` 정책이 있는 IAM 사용자·역할을 사용하세요.

##### installer 실행 순서 (websearch 관련)

전체 installer는 9단계이며, websearch는 **3단계**에서 AgentCore Memory 역할·Knowledge Base IAM 역할과 함께 생성됩니다. 자세한 배포 순서는 [installer.md](./installer.md)를 참조하세요.

| 단계 | 작업 | websearch 관련 |
|------|------|----------------|
| 2/9 | S3 버킷 | — |
| **3/9** | IAM 역할 + AgentCore Gateway | Memory 역할, Gateway 역할 → `agent-gateway` → `websearch` target |
| 4/9 | OpenSearch Serverless | — |
| 5/9 | Knowledge Base | — |
| 4~6 | OpenSearch, Knowledge Base, CloudFront(S3) | `build_app_environment()`로 config 반영 (`sharing_url` 포함) |

```bash
cd agent-skills
python3 installer.py
```

성공 시 로그에 Gateway ID·URL·역할 ARN이 출력되고, `application/config.json`에 아래 필드가 기록됩니다.

| config.json 필드 | 예시 | 용도 |
|------------------|------|------|
| `agentcore_websearch_gateway_name` | `agent-gateway` | Gateway 이름 |
| `agentcore_websearch_gateway_region` | `us-west-2` | Gateway 리전 |
| `agentcore_websearch_gateway_id` | `gw-...` | Gateway 식별자 |
| `agentcore_websearch_gateway_url` | `https://...` | MCP 엔드포인트 URL |
| `agentcore_websearch_gateway_role` | `arn:aws:iam::...:role/...` | Gateway 서비스 역할 ARN |

> **참고:** Application([mcp_config.py](./application/mcp_config.py))은 `config.json`의 URL을 직접 읽지 않고, `bedrock-agentcore-control` API로 `agent-gateway`를 조회합니다. config 필드는 운영·디버깅용 참조입니다.

##### 멱등성 (재실행)

installer는 이미 존재하는 리소스를 건너뜁니다.

- `agent-gateway` Gateway가 있으면 **재생성하지 않고** 기존 Gateway 사용
- `websearch` target이 없으면 추가 생성 후 `synchronize_gateway_targets` 호출
- IAM 역할이 있으면 기존 역할 ARN 반환

동일 AWS 계정에서 여러 프로젝트 installer를 실행해도 Gateway 이름(`agent-gateway`)이 같으면 **하나의 Gateway를 공유**합니다.

##### installer 핵심 코드

Gateway는 `bedrock-agentcore-control` 클라이언트(`us-west-2`)로 생성합니다. Target은 관리형 `web-search` 커넥터를 MCP 타깃으로 등록합니다.

```python
# installer.py — get_or_create_agentcore_websearch_gateway() 요약
response = agentcore_control_client.create_gateway(
    name="agent-gateway",
    description="AgentCore Web Search gateway for agent-skills",
    roleArn=gateway_service_role_arn,
    protocolType="MCP",
    authorizerType="AWS_IAM",
    tags={"project": "agent-skills"},
)
gateway_id = response["gatewayId"]
wait_for_agentcore_gateway_ready(gateway_id)

response = agentcore_control_client.create_gateway_target(
    gatewayIdentifier=gateway_id,
    name="websearch",
    targetConfiguration={
        "mcp": {
            "connector": {
                "source": {"connectorId": "web-search"},
                "configurations": [{"name": "WebSearch", "parameterValues": {}}],
            }
        }
    },
    credentialProviderConfigurations=[
        {"credentialProviderType": "GATEWAY_IAM_ROLE"}
    ],
)
agentcore_control_client.synchronize_gateway_targets(
    gatewayIdentifier=gateway_id,
    targetIdList=[response["targetId"]],
)
```

##### Gateway 삭제 (uninstaller.py)

[uninstaller.py](./uninstaller.py)는 Gateway 삭제를 **기본적으로 묻고, 기본 답은 no**입니다. Gateway를 유지하면 IAM 역할(`role-agentcore-agent-gateway-for-agent-skills`)도 함께 보존됩니다.

```bash
# Gateway 삭제 확인 프롬프트 표시 (기본: no)
python3 uninstaller.py --yes

# Gateway 삭제 확인 없이 함께 삭제
python3 uninstaller.py --yes --delete-agentcore-gateway
```

삭제 순서: Knowledge Base → OpenSearch → **AgentCore Gateway**(target 먼저) → IAM 역할 → `config.json`의 `agentcore_websearch_gateway_*` 필드 제거

#### 동작 구조

```mermaid
flowchart TB
  UI["FastAPI + React (server.py)"]

  subgraph Skills["Agent Skills · skill.py"]
    SK[SkillManager / get_skill_instructions]
  end

  subgraph MCP["MCP · mcp_config.py"]
    LC[load_config websearch]
    GURL[get_agentcore_gateway_mcp_url]
    LSC[load_selected_config]
  end

  subgraph LG["LangGraph · chat.py / langgraph_agent.py"]
    LMS[load_multiple_mcp_server_parameters]
    AUTH[AgentCoreSigV4Auth]
    MSC[MCPAdapter]
    TN[ToolNode]
  end

  GW["AgentCore Gateway\nagent-gateway\nus-west-2"]
  WS["Web Search connector\nbedrock-agentcore:InvokeWebSearch"]

  UI -->|mcp_servers에 websearch| LSC
  UI --> SK
  LSC --> LC
  LC --> GURL
  GURL -->|bedrock-agentcore-control| GW

  LSC --> LMS
  LMS -->|http + SigV4| AUTH
  AUTH --> MSC
  MSC -->|MCP over HTTP| GW
  GW --> WS
  MSC --> TN
  SK --> TN
```

| 구성요소 | 파일 | 설명 |
|----------|------|------|
| UI 선택 | [server.py](./application/server.py) / Web UI | Task 설정의 MCP에 `websearch` 포함 |
| MCP 설정 | [mcp_config.py](./application/mcp_config.py) | Gateway URL 조회 및 `streamable_http` + SigV4 메타데이터 반환 |
| MCP 클라이언트 | [langgraph_agent.py](./application/langgraph_agent.py) | `langchain.mcp.MCPAdapter` / MCPConfig용 connection dict 생성, SigV4 auth 주입 |
| SigV4 인증 | [agentcore_sigv4_auth.py](./application/agentcore_sigv4_auth.py) | httpx2 요청에 `bedrock-agentcore` 서비스 SigV4 서명 |
| Agent 실행 | [chat.py](./application/chat.py) | `run_langgraph_agent()` → `create_agent()` 경로로 MCP·Skill 통합 |

다른 검색 도구와의 비교는 [개요](#개요)를 참조하세요. 도구 로딩과 `MCPAdapter` 연결 방식은 `tavily` 등 stdio MCP 서버에도 동일하게 적용됩니다.

#### Agent에서의 사용 흐름

Task의 MCP 목록에 `"websearch"`가 포함되면 [chat.py](./application/chat.py)의 `create_agent()`로 전달됩니다. Agent 생성 시 `load_selected_config()`로 MCP 설정을 병합하고, `langchain.mcp.MCPAdapter`가 도구 목록을 Agent에 등록합니다. Skill과 함께 선택하면 `websearch`로 수집한 정보를 Skill 워크플로(예: `graphify`, `myslide`)와 함께 활용할 수 있습니다.

초기 기본 선택은 [favorite_tools.json](./application/favorite_tools.json)의 `MCP` 항목이며 `websearch`가 포함되어 있습니다. 사용자 설정이 저장되어 있으면 그 값이 우선합니다. [telegram_bot.py](./application/telegram_bot.py)와 [discord_bot.py](./application/discord_bot.py)도 기본 MCP 설정을 사용합니다.

> **참고:** `mcp.list`의 `agent-gateway` 항목은 같은 서버 이름(`agent-gateway`)으로 고정된 Gateway URL을 등록합니다. 두 항목을 함께 선택하면 목록에서 뒤에 오는 설정이 앞의 설정을 덮어씁니다.

#### MCP 설정

[mcp_config.py](./application/mcp_config.py)에서 `websearch` 타입은 stdio 서버가 아니라 **AgentCore Gateway MCP 엔드포인트**를 가리킵니다. Gateway URL은 `bedrock-agentcore-control` API로 런타임에 조회합니다.

```python
def get_agentcore_gateway_mcp_url(gateway_name: str, gateway_region: str) -> str | None:
    client = boto3.client("bedrock-agentcore-control", region_name=gateway_region)
    try:
        response = client.list_gateways()
        for item in response.get("items", []):
            if item.get("name") != gateway_name:
                continue
            gateway_id = item["gatewayId"]
            gateway = client.get_gateway(gatewayIdentifier=gateway_id)
            return gateway["gatewayUrl"].rstrip("/")
    except Exception as e:
        logger.error(f"Error resolving AgentCore gateway URL for {gateway_name}: {e}")
    return None
```

`load_config("websearch")`는 `agent-gateway`가 **us-west-2**에 존재할 때만 설정을 반환합니다. 없으면 빈 dict를 반환하고 해당 MCP는 건너뜁니다.

```python
elif mcp_type == "websearch":
    gateway_url = get_agentcore_gateway_mcp_url("agent-gateway", "us-west-2")
    if not gateway_url:
        logger.info(
            "AgentCore gateway websearch MCP skipped: "
            "agent-gateway not found in us-west-2."
        )
        return {}
    return {
        "mcpServers": {
            "agent-gateway": {
                "type": "streamable_http",
                "url": gateway_url,
                "auth_type": "aws_sigv4",
                "auth_region": "us-west-2",
                "auth_service": "bedrock-agentcore",
            }
        }
    }
```

| 필드 | 값 | 의미 |
|------|-----|------|
| `type` | `streamable_http` | MCP Streamable HTTP transport |
| `url` | Gateway MCP URL | `get_gateway()`의 `gatewayUrl` |
| `auth_type` | `aws_sigv4` | IAM 자격 증명으로 요청 서명 |
| `auth_region` | `us-west-2` | Gateway 리전 (고정) |
| `auth_service` | `bedrock-agentcore` | SigV4 서비스 이름 |

#### LangGraph MCP 클라이언트 연동

[langgraph_agent.py](./application/langgraph_agent.py)의 `load_multiple_mcp_server_parameters()`는 `mcp_config` 출력을 [langchain.mcp.MCPAdapter](https://docs.langchain.com/oss/python/langchain/mcp) / FastMCP `MCPConfig` 형식으로 변환합니다. `streamable_http`/`http`/`streamable-http` 타입이면서 `auth_type == "aws_sigv4"`인 경우 SigV4 auth 객체를 connection에 붙입니다. MCP Python SDK 2.x 클라이언트는 `httpx2`를 쓰므로 auth도 `httpx2.Auth`여야 합니다.

```python
def load_multiple_mcp_server_parameters(mcp_json: dict):
    """Build per-server configs compatible with langchain.mcp.MCPAdapter / MCPConfig."""
    mcpServers = mcp_json.get("mcpServers")
    server_info = {}
    if mcpServers is not None:
        for server_name, config in mcpServers.items():
            if config.get("type") in ("streamable_http", "http", "streamable-http"):
                connection = {
                    "transport": "http",
                    "url": config.get("url"),
                    "headers": config.get("headers", {}),
                }
                if config.get("auth_type") == "aws_sigv4":
                    connection["auth"] = agentcore_sigv4_auth.AgentCoreSigV4Auth(
                        region=config.get("auth_region", "us-west-2"),
                        service=config.get("auth_service", "bedrock-agentcore"),
                    )
                server_info[server_name] = connection
            else:
                server_info[server_name] = {
                    "transport": "stdio",
                    "command": config.get("command", ""),
                    "args": config.get("args", []),
                    "env": config.get("env", {}),
                }
    return server_info
```

[chat.py](./application/chat.py)의 `create_agent()`는 서버마다 `MCPAdapter`를 만들고 `list_tools()`로 LangGraph 도구를 등록합니다. 서버를 하나씩 열어 도구 이름에 `{server}_` 접두사가 붙지 않게 합니다.

```python
from langchain.mcp import MCPAdapter

mcp_json = mcp_config.load_selected_config(mcp_servers)
server_params = langgraph_agent.load_multiple_mcp_server_parameters(mcp_json)

for server_name, params in server_params.items():
    async with MCPAdapter({"mcpServers": {server_name: params}}) as adapter:
        mcp_tools = await adapter.list_tools()
    tools.extend(mcp_tools)
```

#### SigV4 인증

websearch MCP는 API Key나 Bearer 토큰 대신 **실행 환경의 IAM identity로 HTTP 요청 자체를 SigV4 서명**합니다. [agentcore_sigv4_auth.py](./application/agentcore_sigv4_auth.py)는 httpx2 `Auth` 구현체이며, boto3 세션의 현재 IAM 자격 증명으로 Gateway MCP URL에 대한 요청을 `bedrock-agentcore` 서비스 SigV4로 서명합니다. Gateway IAM 정책·역할 설정은 [agentcore-IAM.md](./agentcore-IAM.md)를 참조하세요.

##### 인증 흐름

```mermaid
sequenceDiagram
    participant Config as mcp_config
    participant Loader as load_multiple_mcp_server_parameters
    participant Client as MCPAdapter
    participant Auth as AgentCoreSigV4Auth
    participant Boto3 as boto3.Session
    participant Gateway as AgentCore Gateway (HTTP)

    Config->>Loader: auth_type=aws_sigv4 설정
    Loader->>Client: connection["auth"] = AgentCoreSigV4Auth(...)
    Client->>Gateway: httpx2 HTTP 요청
    Auth->>Boto3: get_credentials()
    Boto3-->>Auth: access_key, secret_key, token
    Auth->>Auth: SigV4Auth로 Authorization 헤더 생성
    Auth->>Gateway: 서명된 요청 전송
```

| 단계 | 구성요소 | 역할 |
|------|----------|------|
| 1. 설정 | [mcp_config.py](./application/mcp_config.py) | `auth_type`, `auth_region`, `auth_service` 메타데이터 반환 |
| 2. 연결 | [langgraph_agent.py](./application/langgraph_agent.py) | `auth_type == "aws_sigv4"`일 때 `AgentCoreSigV4Auth` 인스턴스를 connection에 연결 |
| 3. 클라이언트 | `MCPAdapter` | `langchain.mcp`가 내부 httpx2 클라이언트에 `auth` 객체 연결 |
| 4. 서명 | [agentcore_sigv4_auth.py](./application/agentcore_sigv4_auth.py) | 요청마다 boto3 credential으로 SigV4 서명 후 헤더 주입 |
| 5. 검증 | AgentCore Gateway | IAM으로 `Authorization` 헤더 검증 (`authorizerType: AWS_IAM`) |

##### 1단계: connection에 auth 객체 연결

[langgraph_agent.py](./application/langgraph_agent.py)의 `load_multiple_mcp_server_parameters()`는 MCP 서버가 `streamable_http`/`http`/`streamable-http` 타입이고 `auth_type: "aws_sigv4"`인 경우에만 `connection` 딕셔너리에 `auth` 키를 추가합니다. 클라이언트 transport는 MCPConfig 호환을 위해 `http`로 정규화됩니다.

```python
if cfg.get("auth_type") == "aws_sigv4":
    connection["auth"] = agentcore_sigv4_auth.AgentCoreSigV4Auth(
        region=cfg.get("auth_region", "us-west-2"),
        service=cfg.get("auth_service", "bedrock-agentcore"),
    )
```

- `region`: SigV4 서명에 쓰는 AWS 리전 (websearch는 `us-west-2`)
- `service`: SigV4 서비스 이름 (`bedrock-agentcore`)

이 단계는 credential을 직접 다루지 않고, **“이 MCP 서버는 IAM SigV4로 인증한다”**는 플래그를 connection 객체에 달아주는 설정입니다.

##### 2단계: AWS Credential 획득 및 SigV4 서명

MCP 클라이언트가 Gateway URL로 HTTP 요청을 보낼 때마다 httpx2가 `AgentCoreSigV4Auth.auth_flow()`를 호출합니다.

```python
class AgentCoreSigV4Auth(httpx2.Auth):
    def auth_flow(self, request: httpx2.Request):
        credentials = boto3.Session().get_credentials().get_frozen_credentials()
        headers = dict(request.headers)
        body = request.content

        aws_request = AWSRequest(
            method=request.method,
            url=str(request.url),
            data=body,
            headers=headers,
        )
        SigV4Auth(credentials, self.service, self.region).add_auth(aws_request)
        prepared = aws_request.prepare()

        for key, value in prepared.headers.items():
            request.headers[key] = value

        yield request
```

**Credential 소스 (boto3 기본 chain)**

코드에 access key를 하드코딩하지 않습니다. `boto3.Session().get_credentials()`가 실행 환경에서 자격 증명을 자동으로 찾습니다.

| 우선순위 | 소스 |
|---------|------|
| 1 | 환경 변수 (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN`) |
| 2 | `~/.aws/credentials` |
| 3 | EC2/ECS/Lambda IAM Role (instance metadata 등) |
| 4 | `AWS_PROFILE`로 지정한 프로파일 |

`.get_frozen_credentials()`는 요청 시점의 credential을 불변 스냅샷으로 고정합니다. STS 임시 credential인 경우 `token`(session token)도 포함됩니다.

**SigV4 서명 과정**

1. httpx2가 Gateway로 보낼 HTTP 요청(method, URL, body, headers)을 `botocore.awsrequest.AWSRequest`로 감쌉니다.
2. `botocore.auth.SigV4Auth(credentials, "bedrock-agentcore", "us-west-2").add_auth()`가 AWS Signature Version 4 서명을 계산합니다.
3. 서명 결과가 `Authorization`, `X-Amz-Date`, `X-Amz-Security-Token`(임시 credential인 경우) 등의 헤더로 요청에 추가됩니다.
4. 서명된 요청이 AgentCore Gateway(`authorizerType: AWS_IAM`)로 전송되고, Gateway가 IAM으로 서명을 검증합니다.

##### 런타임 요구사항

로컬 개발 환경에서 **실행 환경의 AWS credential**(프로파일 등)이 Gateway 호출 권한을 가져야 합니다. 최소 `bedrock-agentcore:InvokeGateway`, `bedrock-agentcore:InvokeWebSearch`가 허용된 IAM 사용자·역할이어야 합니다.

#### 참고 문서

- [Getting ranked web search results with the Web Search Tool connector](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-target-connector-web-search-tool.html)
- [Connector versions](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-target-connector-versions.html)
- [Define the gateway target configuration](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-add-target-api-target-config.html)
- [Announcing Web Search on Amazon Bedrock AgentCore: Ground your AI agents in current, accurate web knowledge](https://aws.amazon.com/ko/blogs/aws/announcing-web-search-on-amazon-bedrock-agentcore-ground-your-ai-agents-in-current-accurate-web-knowledge/)

### 직접 호출

[`InvokeWebSearch`](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/web-search-api.html) API를 사용하면 Gateway와 Target을 만들지 않고 AWS SDK나 AWS CLI로 바로 웹을 검색할 수 있습니다. 요청은 AgentCore data plane 엔드포인트의 `POST /web-search/{webSearchId}/invoke`로 전송되며, SDK·CLI가 `bedrock-agentcore` 서비스 이름으로 SigV4 서명을 처리합니다.

```mermaid
flowchart LR
  APP["애플리케이션 / 에이전트 루프 / 파이프라인"] -->|"invoke_web_search (SigV4)"| DP["bedrock-agentcore.us-west-2.amazonaws.com"]
  DP -->|"bedrock-agentcore:InvokeWebSearch"| IDX["Amazon 웹 인덱스"]
  IDX -->|"results[]"| APP
```

> **참고:** 현재 agent-skills는 Gateway MCP 방식만 구현되어 있습니다. 아래 코드는 직접 호출을 적용할 때 참고하는 예시입니다.

#### 사전 준비

- 지원 리전: `us-east-1`, `us-east-2`, `us-west-2`, `eu-west-1`, `ap-northeast-1`, `ap-southeast-2`
- Boto3 1.43.127 이상(`userLocation`은 1.44.11 이상) 또는 최신 AWS CLI. agent-skills의 [requirements.txt](./requirements.txt)는 `boto3>=1.44.19`이므로 조건을 충족합니다.
- **호출하는 주체**(IAM 사용자, 런타임 실행 역할 등)에 아래 권한이 필요합니다. installer가 만드는 정책은 Gateway 서비스 역할에만 붙으므로, 직접 호출하는 실행 역할에는 별도로 부여해야 합니다.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "AllowInvokeWebSearch",
      "Effect": "Allow",
      "Action": "bedrock-agentcore:InvokeWebSearch",
      "Resource": "arn:aws:bedrock-agentcore:us-west-2:aws:tool/web-search.v1"
    }
  ]
}
```

ARN의 계정 필드는 AWS 소유 도구임을 나타내는 리터럴 `aws`입니다. AWS 관리형 정책 `BedrockAgentCoreFullAccess`에도 이 권한이 포함되어 있습니다.

#### 호출 예시

##### Boto3

```python
import boto3
from botocore.exceptions import ClientError

client = boto3.client("bedrock-agentcore", region_name="us-west-2")

try:
    response = client.invoke_web_search(
        webSearchId="web-search.v1",
        searchQuery="Amazon Bedrock AgentCore release announcements",
        maxResults=5,
        filters={
            "domainFilter": {"include": ["aws.amazon.com"]},
            "publishedDateFilter": {
                "publishedAfter": "2026-11-01T00:00:00Z",
                "publishedBefore": "2026-11-30T23:59:59Z",
            },
        },
    )
except ClientError as error:
    print(error.response["Error"]["Code"], error.response["Error"]["Message"])
    raise

for result in response["results"]:
    print(result.get("title"), result.get("url"), result.get("publishedAt"))
    print(result["text"])
```

국가에 맞춘 결과가 필요하면 `userLocation={"country": "KR"}`을 추가합니다.

##### AWS CLI

```bash
aws bedrock-agentcore invoke-web-search \
  --region us-west-2 \
  --web-search-id web-search.v1 \
  --search-query "Amazon Bedrock AgentCore release announcements" \
  --max-results 5 \
  --filters '{
    "domainFilter": {"include": ["aws.amazon.com"]},
    "publishedDateFilter": {
      "publishedAfter": "2026-11-01T00:00:00Z",
      "publishedBefore": "2026-11-30T23:59:59Z"
    }
  }'
```

##### AWS 콘솔

AgentCore 콘솔의 **Connections → Web Search**에서 코드를 작성하기 전에 필터를 설정하고 검색을 테스트할 수 있습니다. 같은 설정으로 코드 스니펫을 생성하거나 Gateway Target을 만들 수도 있습니다.

#### 요청 필드

| 필드 | 타입 | 필수 | 설명 |
|------|------|------|------|
| `webSearchId` | string | O | AWS 관리형 도구 ID `web-search.v1` (URI 경로로 전달) |
| `searchQuery` | string | O | 검색어, 1~200자 |
| `maxResults` | integer | X | 1~25, 기본 25 |
| `filters.domainFilter.include` | list[string] | X | 포함할 도메인 1~100개 |
| `filters.domainFilter.exclude` | list[string] | X | 제외할 도메인 1~100개 |
| `filters.publishedDateFilter.publishedAfter` | timestamp | X | 게시 시각 하한 (포함) |
| `filters.publishedDateFilter.publishedBefore` | timestamp | X | 게시 시각 상한 (포함) |
| `userLocation.country` | string | X | ISO 3166-1 alpha-2 국가 코드 ([API 레퍼런스](https://docs.aws.amazon.com/bedrock-agentcore/latest/APIReference/API_InvokeWebSearch.html) 기준) |

- 도메인은 스킴과 경로 없이 이름만 지정하며(최대 253자), 루트 도메인은 하위 도메인까지 포함합니다. 빈 목록은 허용되지 않습니다.
- 시간 없이 날짜만 주면 SDK·CLI는 해당 일자 00:00 UTC로 보냅니다. 하루 전체를 포함하려면 `publishedBefore`를 `2026-11-30T23:59:59Z`처럼 지정합니다.
- 정의되지 않은 최상위 필드(예: MCP의 `query`)를 보내거나 `publishedAfter`가 `publishedBefore`보다 늦으면 `ValidationException`이 발생합니다.
- 국가 코드를 생략하면 검색어로 지역을 추정하거나 `en_US`를 기본으로 사용할 수 있습니다.
- 요청 본문은 최대 32 KiB입니다.

#### 응답

`results`는 순위순 배열입니다. 페이지네이션은 없고 결과가 `maxResults`보다 적을 수 있습니다.

| 필드 | 타입 | 항상 포함 | 설명 |
|------|------|-----------|------|
| `text` | string | O | 페이지 본문 발췌 |
| `title` | string | X | 페이지 제목 |
| `url` | string | X | 페이지 URL |
| `publishedAt` | timestamp | X | 게시 시각 (모르면 생략) |

```json
{
  "results": [
    {
      "title": "Release highlights",
      "url": "https://docs.example.net/releases/highlights",
      "text": "The January release adds support for scheduled reports...",
      "publishedAt": "2026-01-15T17:00:00Z"
    }
  ]
}
```

선택 필드는 `.get()`으로 읽습니다. Boto3는 `publishedAt`을 `datetime`으로 반환하므로 JSON 직렬화 시 `default=str` 등으로 변환합니다.

#### LangChain / LangGraph 연동

##### langchain-aws 툴킷

`langchain-aws` 1.9.3 이상과 `bedrock-agentcore` 1.26.0 이상에서 `create_web_search_toolkit`을 사용할 수 있습니다. Gateway 인자를 주지 않으면 `InvokeWebSearch` API를 호출합니다. `exclude_domains`, `published_after`, `max_searches` 같은 인자로 모델이 바꿀 수 없는 검색 조건과 횟수 한도를 걸 수 있습니다.

```python
from langchain.agents import create_agent
from langchain_aws.tools import create_web_search_toolkit

# model: 사용할 LangChain chat model
toolkit, tools = create_web_search_toolkit(region="us-west-2")
agent = create_agent(
    model,
    tools=tools,
    system_prompt="Cite the URL of every fact you use.",
)
```

현재 [requirements.txt](./requirements.txt)의 최소 버전(`langchain_aws>=1.6.1`, `bedrock-agentcore` 버전 미지정)은 이 기능을 보장하지 않으므로 도입 시 최소 버전을 올려야 합니다. 프레임워크 없이 쓸 때는 AgentCore Python SDK의 `bedrock_agentcore.tools.web_search_client.WebSearchClient`도 있습니다.

##### 커스텀 도구로 감싸기

```python
import json

import boto3
from langchain.tools import tool

client = boto3.client("bedrock-agentcore", region_name="us-west-2")


@tool
def web_search(query: str) -> str:
    """Search the web for current information. Keep the query under 200 characters."""
    response = client.invoke_web_search(
        webSearchId="web-search.v1",
        searchQuery=query[:200],
        maxResults=5,
    )
    return json.dumps(response["results"], ensure_ascii=False, default=str)


# create_agent(model, tools=[web_search])
```

#### 운영

- **할당량:** 계정당 리전별 초당 10건이 기본이며, AWS Support를 통해 리전별로 증설을 요청할 수 있습니다.
- **[PrivateLink](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/web-search-api-privatelink.html):** `com.amazonaws.<region>.bedrock-agentcore` 인터페이스 VPC 엔드포인트를 만들고 private DNS를 켜면 코드 변경 없이 VPC 내부 경로로 호출합니다. 엔드포인트 정책은 IAM 정책과 함께 적용됩니다. 이 엔드포인트는 Runtime, Memory 등 다른 data plane API와 공유합니다.
- **[CloudTrail](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/web-search-api-cloudtrail.html):** 데이터 이벤트로 기록되며 기본값은 비활성입니다. trail 또는 event data store에 리소스 유형 `AWS::BedrockAgentCore::WebSearch`의 advanced event selector를 추가합니다(별도 과금). `requestParameters`에는 `webSearchId`와 `maxResults`만 남고 검색어와 필터는 기록되지 않습니다.

#### 오류 처리

| 오류 | HTTP | 원인 및 조치 |
|------|------|--------------|
| `ValidationException` | 400 | 검색어 길이, `maxResults` 범위, 빈 도메인 목록, 잘못된 날짜 등 요청 수정 |
| `AccessDeniedException` | 403 | 호출 주체의 `InvokeWebSearch` 권한과 SCP·VPC 엔드포인트 정책 확인 |
| `ResourceNotFoundException` | 404 | `webSearchId`를 `web-search.v1`로 지정 |
| `ThrottlingException` | 429 | 지수 백오프로 재시도하거나 할당량 증설 |
| `InternalServerException` | 500 | 지수 백오프로 재시도 |
| `ServiceUnavailableException` | 503 | 재시도. `retryAfterSeconds`가 있으면 그만큼 대기 |

#### 참고 문서

- [Search the web using Amazon Bedrock AgentCore Web Search](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/web-search-api.html)
- [Get started with AgentCore Web Search](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/web-search-api-get-started.html)
- [AgentCore Web Search request and response](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/web-search-api-reference.html)
- [InvokeWebSearch API Reference](https://docs.aws.amazon.com/bedrock-agentcore/latest/APIReference/API_InvokeWebSearch.html)
- [Troubleshoot AgentCore Web Search](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/web-search-api-troubleshooting.html)
- [Introducing the Web Search API on Amazon Bedrock AgentCore](https://aws.amazon.com/blogs/machine-learning/introducing-the-web-search-api-on-amazon-bedrock-agentcore/)
- [Amazon Bedrock AgentCore now offers a Web Search API](https://aws.amazon.com/about-aws/whats-new/2026/11/amazon-bedrock-agentcore-web-search-api/)

## Tavily

[Tavily](https://tavily.com) Search API를 사용하는 외부 웹 검색 서비스입니다. MCP 서버와 Agent Skill 두 경로로 제공되며, 모두 `tavily-python` 패키지와 Tavily API Key가 필요합니다. 검색어는 AWS 밖의 Tavily 서비스로 전달됩니다.

### API Key 설정

[utils.py](./application/utils.py)가 로드될 때 다음 순서로 키를 찾습니다.

1. `application/config.json`의 `tavily_api_key`
2. 없으면 AWS Secrets Manager의 `tavilyapikey` 시크릿에서 `tavily_api_key` 필드를 읽고 `config.json`에 저장

찾은 키는 `TAVILY_API_KEY` 환경 변수에도 설정됩니다. MCP 서버는 `utils.tavily_key`를, Skill 스크립트는 `TAVILY_API_KEY` 환경 변수를 사용합니다. 따라서 MCP 서버를 쓰려면 `config.json`이나 Secrets Manager에 키가 있어야 합니다. `tavilyapikey`는 공유 시크릿이라 `uninstaller.py --delete-shared-secrets`를 지정할 때만 삭제됩니다.

### MCP 서버

MCP에서 `tavily`를 선택하면 [mcp_config.py](./application/mcp_config.py)가 [mcp_server_tavily.py](./application/mcp_server_tavily.py)를 stdio 서버 `tavily-search`로 등록합니다.

| 도구 | 동작 | 기본값 |
|------|------|--------|
| `tavily_web_search` | 일반 웹 검색 결과 반환 | `search_depth="basic"`, `max_results=5` |
| `tavily_answer_search` | `include_answer=True`로 합성 답변과 출처를 함께 반환 | `search_depth="advanced"`, `max_results=5` |
| `tavily_news_search` | `topic="news"`로 최근 뉴스 검색 | `days=3`, `max_results=5` |

- 세 도구 모두 `query`가 필수이고 `max_results`, `include_domains`, `exclude_domains`를 받습니다. `search_depth`는 `basic` 또는 `advanced`입니다.
- 결과는 `Title`, `URL`, `Content`와 게시일(`Published`, 있을 때만)을 담은 텍스트로 반환됩니다.
- 키가 없거나 잘못됐거나 사용 한도를 넘으면 예외 대신 오류 문자열을 반환합니다.

### tavily-search Skill

[tavily-search](./application/skills/tavily-search/SKILL.md) Skill을 선택하면 Agent가 `bash` 도구로 [search.py](./application/skills/tavily-search/scripts/search.py)를 실행합니다. `youtube-advisor` Skill도 추가 확인이 필요할 때 이 스크립트를 우선 사용하도록 안내합니다.

```bash
# application/ 디렉터리 기준
python skills/tavily-search/scripts/search.py "latest AI developments" --max-results 5
python skills/tavily-search/scripts/search.py "quantum computing breakthroughs" --depth advanced --format text
```

| 옵션 | 설명 |
|------|------|
| `--max-results N` | 결과 수 (기본 5) |
| `--depth basic\|advanced` | 검색 깊이 (기본 `basic`, `advanced`는 크레딧을 더 사용) |
| `--no-answer` | 기본으로 포함되는 합성 답변 제외 |
| `--raw-content` | 페이지 원문 포함 |
| `--format json\|text` | 출력 형식 (기본 `json`) |

JSON 출력에는 `answer`와 `results`(`title`, `url`, `content`, `score`)가 들어 있습니다. 도메인 필터와 뉴스 전용 검색은 MCP 서버에서만 지원합니다.

## web_fetch (본문 가져오기)

[web_fetch_tools.py](./application/web_fetch_tools.py)는 주어진 URL의 내용을 HTTP로 가져오는 in-process LangChain 도구입니다. [langgraph_agent.py](./application/langgraph_agent.py)의 `get_builtin_tools()`가 항상 연결하므로 MCP로 따로 선택할 필요가 없습니다. 예전 stdio MCP 서버를 대체하며, 저장된 선택에 `web_fetch`가 남아 있어도 `load_config()`는 빈 설정을 반환합니다.

| 도구 | 반환 내용 | 용도 |
|------|-----------|------|
| `get_markdown` | 제목, 목록, 링크, 표를 유지한 Markdown | 웹 페이지 읽기 기본값 |
| `get_markdown_summary` | `header`, `footer`, `nav`, `aside`, `form`을 뺀 본문(`main` 또는 `article`)의 Markdown | 기사, 블로그, 문서 |
| `get_raw_text` | 변환하지 않은 원문 | JSON, XML, CSV, 일반 텍스트 |
| `get_rendered_html` | 스크립트 등을 제거한 정적 HTML | HTML 구조 확인 |

네 도구 모두 `url` 하나만 받고, 실패하면 `Error: ...` 문자열을 반환합니다.

- **제약:** `requests`와 BeautifulSoup만 사용하므로 JavaScript를 실행하지 않습니다. 이름과 달리 `get_rendered_html`도 정적 HTML을 반환하며, 클라이언트에서 렌더링되는 SPA의 내용은 빠집니다.
- **제한값:** 타임아웃 20초, 본문 약 5 MiB, 리다이렉트 최대 5회
- **SSRF 방어:** http/https만 허용하고, 리다이렉트의 각 단계에서 사설·루프백·링크로컬 등 비공개 주소로 해석되는 호스트를 차단합니다.
- **컨텍스트 보호:** 결과가 길면 모델 입력에서 가운데를 잘라 약 10,000 토큰으로 제한합니다. ([Context Window Management](./README.md#context-window-management))

## 기타 검색 도구

### 브라우저 기반 검색

[mcp_server_brower_use.py](./application/mcp_server_brower_use.py)의 `browser_web_search`는 실제 브라우저로 검색 결과 페이지를 열어 제목, URL, 스니펫을 추출합니다. MCP에서 `browser-use`를 선택하면 사용할 수 있습니다.

| 인자 | 기본값 | 설명 |
|------|--------|------|
| `query` | 필수 | 검색어 |
| `search_engine` | `google` | `google`, `bing`, `naver` |
| `max_results` | `5` | 추출할 결과 수 |
| `headed` | `false` | 브라우저 창 표시 여부 |
| `profile` | 자동 | 사용할 Chrome 프로필 |

브라우저를 띄우므로 API 기반 검색보다 느리고 검색 엔진의 페이지 구조에 영향을 받습니다. 일반 검색에는 AgentCore나 Tavily를 쓰고, 상호작용·로그인 세션·JS 렌더링이 필요할 때 Browser Use를 사용합니다. 자세한 내용은 [browser-use.md](./browser-use.md)를 참조하세요.

### 분야별 검색 도구

| 대상 | MCP / Skill | 구현 및 대표 도구 |
|------|-------------|-------------------|
| AWS 공식 문서 | MCP `aws-document` | `awslabs.aws-documentation-mcp-server`의 `search_documentation`. 설치돼 있지 않으면 `uvx`로 실행 |
| arXiv 논문 | MCP `arxiv-manual` | [mcp_server_arxiv.py](./application/mcp_server_arxiv.py): `search_papers`, `read_paper` |
| 의학 문헌 | MCP `pubmed` | [mcp_server_pubmed.py](./application/mcp_server_pubmed.py): `pubmed_search`, `pubmed_get_article` |
| 임상시험 | MCP `clinicaltrial` | [mcp_server_clinicaltrial.py](./application/mcp_server_clinicaltrial.py): `get_studies_by_keyword`, `get_full_study_details` |
| 화합물 활성 | MCP `chembl` | [mcp_server_chembl.py](./application/mcp_server_chembl.py): `compount_activity`, `target_activity` |
| 최근 30일 여론 동향 | MCP / Skill `last30days` | MCP는 AgentCore Runtime 원격 서버(SigV4, URL 또는 ARN 설정 필요), Skill은 [last30days](./application/skills/last30days/SKILL.md) |
| YouTube | MCP / Skill `youtube-advisor` | MCP는 AgentCore Runtime 원격 서버(SigV4), Skill은 [youtube-advisor](./application/skills/youtube-advisor/SKILL.md) |
| 도서 | Skill `book-search` | [book-search](./application/skills/book-search/SKILL.md): 교보문고 카탈로그 검색 |

내부 문서 검색은 이 문서의 범위 밖이며 `retrieve`, `aws-context` Skill이 담당합니다.

## 실행

[README.md](./README.md)의 설치·실행 절차와 동일합니다.

```bash
./run_local.sh
# 또는
uvicorn application.server:app --host 0.0.0.0 --port 8501
```

사이드바 **MCP**에서 `websearch` 또는 `tavily`를 선택하거나, `tavily-search` Skill을 선택한 뒤 질의합니다. `websearch`를 선택했는데 Gateway가 없으면 로그에 `agent-gateway not found in us-west-2`가 출력되고 해당 MCP만 제외됩니다.

```text
최근 AWS AgentCore 발표 내용을 websearch로 조사하고, myslide 스킬로 요약 슬라이드를 만들어 주세요.
```

## 관련 파일

| 파일 | 역할 |
|------|------|
| [installer.py](./installer.py) | Gateway IAM 역할·`agent-gateway`·`websearch` target 생성, `config.json` 기록 |
| [uninstaller.py](./uninstaller.py) | Gateway·target 삭제 (`--delete-agentcore-gateway`) |
| [installer.md](./installer.md) | 전체 인프라 배포 순서·리소스 명세 |
| [agentcore-IAM.md](./agentcore-IAM.md) | SigV4 인증 및 Gateway IAM 정책 상세 |
| [application/mcp_config.py](./application/mcp_config.py) | websearch MCP 정의, Gateway URL 조회 |
| [application/langgraph_agent.py](./application/langgraph_agent.py) | MCP connection 변환, 내장 도구 등록 |
| [application/agentcore_sigv4_auth.py](./application/agentcore_sigv4_auth.py) | httpx2 SigV4 auth |
| [application/server.py](./application/server.py) | FastAPI Web UI 진입점 |
| [application/web/](./application/web/) | React SPA |
| [application/chat.py](./application/chat.py) | LangGraph Agent 생성 및 MCP 도구 등록 |
| [application/utils.py](./application/utils.py) | Tavily API Key 로드, 기본 MCP 선택 |
| [application/mcp_server_tavily.py](./application/mcp_server_tavily.py) | Tavily MCP 서버 |
| [application/skills/tavily-search/](./application/skills/tavily-search/) | Tavily Skill과 검색 스크립트 |
| [application/web_fetch_tools.py](./application/web_fetch_tools.py) | URL 본문을 가져오는 내장 도구 |
| [application/mcp_server_brower_use.py](./application/mcp_server_brower_use.py) | 브라우저 자동화 및 `browser_web_search` |
