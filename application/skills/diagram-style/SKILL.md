---
name: diagram-style
description: >
  skill name은 diagram-style 입니다. MUST: 구조·계층·흐름·아키텍처·파이프라인·시퀀스
  설명 시 ASCII/유니코드 박스 그림(+-|/v┌┐) 금지, 반드시 ```mermaid 코드블록 사용.
  Trigger: "전체 구조", "한눈에", "흐름", "동작 플로우", "아키텍처 개요", "파이프라인",
  "시퀀스", "다이어그램", "어떻게 동작", flowchart, mermaid.
  AWS 공식 아이콘·VPC 구성도만 architecture-drawer, 발표만 myslide.
  개념/계층 개요는 Mermaid (ASCII로 대체 금지).
---

# diagram-style — Mermaid only (no ASCII boxes)

채팅 UI는 ` ```mermaid ` 를 다이어그램으로 렌더합니다.
**구조·계층·흐름을 그릴 때는 Mermaid만 사용합니다.**

## HARD RULE

1. **MUST** 출력: ` ```mermaid ` … ` ``` ` (language 태그 `mermaid` 필수)
2. **FORBIDDEN**: ASCII/유니코드 박스 아트
   - `+`, `-`, `|`, `/`, `\`, `v`, `^`, `->`, `=>`
   - `─│┌└┐┘├┤┬┴┼` 등 박스 드로잉 문자
   - 모노스페이스로 Public/Private Subnet 테두리를 그린 텍스트 박스
   - language 없는 ` ``` ` 또는 ` ```text ` 안에 구조를 그리는 것

잘못된 예 (절대 이렇게 쓰지 말 것):

```text
        INTERNET
           |
       Route 53
           v
   +------------------+
   | Public Subnet    |
   | ALB / NAT        |
   +------------------+
           |
           v
   +------------------+
   | Private App      |
   +------------------+
```

올바른 예 (이렇게 쓸 것):

````markdown
```mermaid
flowchart TB
  NET[Internet] --> R53[Route 53 DNS]
  R53 --> PUB
  subgraph PUB["① Public Subnet · Web Tier"]
    ALB[ALB]
    NAT[NAT Gateway]
  end
  PUB --> APP
  subgraph APP["② Private App Subnet · App Tier"]
    EC2[EC2 + ASG<br/>또는 ECS/EKS/Lambda]
  end
  APP --> DB
  subgraph DB["③ Private DB Subnet · Data Tier"]
    RDS[RDS Multi-AZ / ElastiCache]
  end
```
````

## When to use what

| 목적 | 포맷 |
|------|------|
| 개념·계층 개요·데이터/요청 흐름·시퀀스·상태 | **Mermaid** |
| AWS 공식 아이콘이 필요한 인프라 구성도 | **architecture-drawer** |
| 발표 슬라이드 | **myslide** |

개념 설명·“전체 구조 한눈에”는 **항상 Mermaid**.  
architecture-drawer를 안 쓸 때 ASCII로 대체하지 마세요.

## Mermaid rules

- `flowchart TB` (계층/탑다운), `flowchart LR` (파이프라인), `sequenceDiagram`, `stateDiagram-v2`
- 계층·단계는 `subgraph`로 묶기
- 노드 **8~12개 이하**, 라벨은 짧고 `<br/>`로 역할 보강 (한글 OK)
- 화살표 라벨은 최소화
- 답변에 코드블록을 **직접** 넣기 (파일/PNG 변환 불필요)

## Preferred patterns

- **Tiered (TB)**: Internet → edge → public → private app → data
- **Fan-in → hub → pipeline (LR)**: 여러 소스 → 중앙 → 후속
- **Sequence**: 클라이언트 → API → 서비스 → DB
