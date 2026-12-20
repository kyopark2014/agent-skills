---
name: aws-context
description: agent-skills Managed Knowledge Base(agent-skills-managed-kb) 문서를 조회합니다. Documents에 올린 마크다운을 Retrieve로 검색할 때 사용합니다. "문서에서 찾아줘", "managed knowledge base", "지식베이스", "업로드한 문서" 요청에 사용합니다.
---

# aws-context (agent-skills Managed KB)

agent-skills가 생성한 **Managed Knowledge Base**를 조회합니다.

| 항목 | 값 |
|------|------|
| 설정 | `application/config.json` |
| Managed KB | `managed_knowledge_base_name` = `agent-skills-managed-kb` |
| ID | `managed_knowledge_base_id` |
| 문서 위치 | `{user}/documents/markdown/` |

`aws-context-managed-kb`, `agentic-work-managed-kb`, OpenSearch KB(`knowledge_base_id`)를 조회하지 마세요.

스크립트 JSON만 근거로 답하세요. 추측으로 인용을 만들지 마세요.

## When to Use

- Documents에 올린 파일 내용 질의
- Managed KB 문서 검색
- 업로드 문서의 출처(url / documentId) 확인

## Script Location

application working directory 기준 전체 경로를 사용하세요.

| 스크립트 | 용도 |
| --- | --- |
| `skills/aws-context/scripts/query_context.py` | 조회 CLI (`status` / `retrieve`) |
| `skills/aws-context/scripts/context_client.py` | Managed KB Retrieve 헬퍼 (직접 실행하지 않음) |

**IMPORTANT**: `scripts/...`로 줄이지 말고 위 전체 경로를 사용하세요.  
ad-hoc `boto3`/`aws` CLI를 새로 짜지 말고 이 스크립트만 실행하세요.

## Commands

| 명령 | 용도 |
|------|------|
| `status` | `application/config.json`의 Managed KB ID·이름·데이터 소스 확인 |
| `retrieve` | Managed KB `Retrieve`로 문서 검색 |

## Workflow

1. **상태 확인** — `status`로 `managed_knowledge_base_id`가 `agent-skills-managed-kb`인지 확인합니다.
2. **문서 질의** — `retrieve`.
3. 사용자에게는 한국어로 요약하고, **근거(sources / documentId / url)** 를 밝히세요.

## Quick Start

```bash
python skills/aws-context/scripts/query_context.py status

python skills/aws-context/scripts/query_context.py retrieve "업로드한 문서의 핵심 내용"
python skills/aws-context/scripts/query_context.py retrieve "error code" --max-results 5
```

### Agent usage

```python
import subprocess

CLI = "skills/aws-context/scripts/query_context.py"

r = subprocess.run(["python", CLI, "status"], capture_output=True, text=True)
print(r.stdout)

r = subprocess.run(
    ["python", CLI, "retrieve", "업로드된 문서의 핵심 내용"],
    capture_output=True, text=True,
)
print(r.stdout)
```

## Groundness (출처)

`retrieve` 결과는 다음을 포함합니다.

| 필드 | 용도 |
|------|------|
| `knowledge_base_id` / `knowledge_base_name` | 조회한 Managed KB |
| `sources[]` | `documentId`, `title`, `uri`, `url`, `content` |
| `retrievedContext[]` | 문서 본문 스니펫 |

답변 시:
1. 본문에서 주장한 내용은 `sources` / `retrievedContext`의 문서만 인용하세요.
2. 가능하면 문서 **title**과 **url**(없으면 `documentId`)을 함께 적으세요.
3. 출처 없는 세부 수치·문구는 만들지 마세요.
4. `knowledge_base_name`이 `agent-skills-managed-kb`가 아니면 결과를 쓰지 말고 `status`를 다시 확인하세요.

## Critical Rules

1. ad-hoc `boto3`/`aws` CLI를 새로 짜지 마세요. 위 스크립트만 사용합니다.
2. 문서 내용은 `retrieve`의 `sources`/`retrievedContext`만 인용하세요.
3. 스크립트 오류 JSON(`ok: false`)을 사용자에게 숨기지 말고 원인을 짧게 설명하세요.
4. 문서 답변 끝에는 사용한 출처(title + url/documentId)를 짧게 나열하세요.
5. 다른 프로젝트 Managed KB(`aws-context-managed-kb`, `agentic-work-managed-kb`)로 바꾸지 마세요.

## Config

스크립트는 `application/config.json`을 기준으로 합니다.

1. `AWS_CONTEXT_CONFIG` 환경변수(지정 시)
2. `skills/aws-context/config.json` (보조)
3. `application/config.json` (우선 — `managed_knowledge_base_id` / `sharing_url`)

필요 권한: Bedrock `Retrieve`, `GetKnowledgeBase`.  
의존성: `boto3`.

## Response Style

- 한국어 **합니다체**
- 표·목록으로 결과를 정리
- 긴 retrievedContext는 핵심만 요약
- 문서 질의는 반드시 출처(groundness)를 포함

## Troubleshooting

### `managed_knowledge_base_id missing`

`application/config.json`의 `managed_knowledge_base_id` / `managed_knowledge_base_name`을 확인하세요. Documents 동기화 시 Managed KB가 생성됩니다.

### 다른 KB 문서가 나옴

`status`의 `managedKnowledgeBase.name`이 `agent-skills-managed-kb`인지 확인하세요. skill이 sibling `aws-context` 설정을 읽으면 안 됩니다.

### AccessDenied

실행 역할에 해당 Managed KB `Retrieve` 권한이 있는지 확인하세요.
