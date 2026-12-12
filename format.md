# Claude Knowledge Wiki — last30days 조사 (2026-12-09)

조사 기간: 2026-11-09 \~ 2026-12-09 (last30days v4.8.0)  
수집 범위: Reddit 29, TikTok 20, Instagram 3, Hacker News 15, dev.to 4, Polymarket 12 + 웹 보완 검색

관련 노트: [[Karpathy의 LLM Wiki 비교]]

## 목차

- [1. 개요](#1-개요)
- [2. 공식 레퍼런스 구현 (claude-quickstarts)](#2-공식-레퍼런스-구현-claude-quickstarts)
  - [2.1 EDGAR fetch (원문 준비 단계)](#21-edgar-fetch-원문-준비-단계)
- [3. 동작 구조](#3-동작-구조)
- [4. 벤치마크와 비용](#4-벤치마크와-비용)
- [5. 공식 문서가 밝힌 한계](#5-공식-문서가-밝힌-한계)
- [6. 커뮤니티 반응](#6-커뮤니티-반응)
- [7. 팀 KB와 권한 이슈](#7-팀-kb와-권한-이슈)
- [8. 핵심 패턴 요약](#8-핵심-패턴-요약)
- [9. 조사 범위의 한계](#9-조사-범위의-한계)
- [10. 후속 검토 아이디어](#10-후속-검토-아이디어)
- [11. 출처](#11-출처)

## 1. 개요

Knowledge Wiki는 **문서 코퍼스를 한 번만 읽어 출처가 달린 마크다운 위키로 증류하고, 이후 질문은 원문 대신 위키로 답하는 패턴**입니다. RAG가 질의마다 원문을 다시 읽고 문서 간 관계를 재구성하는 것과 달리, 엔티티 통합·사실 검증·충돌 식별을 **빌드 시점**으로 옮기는 것이 핵심입니다.

최근 30일 동안 가장 큰 소식은 Anthropic이 공식 예제를 `anthropics/claude-quickstarts` 저장소의 `managed-agents/knowledge-wiki`로 공개한 것입니다. 커뮤니티는 이를 Andrej Karpathy가 제안한 "LLM Wiki" 패턴(raw/ → Claude가 관리하는 wiki/ → CLAUDE.md 규칙, index.md·log.md)의 공식 버전으로 받아들이고 있습니다.

## 2. 공식 레퍼런스 구현 (claude-quickstarts)

- **위치**: `anthropics/claude-quickstarts/managed-agents/knowledge-wiki`
- **저장소**: Claude Managed Agents(beta)의 **메모리 스토어**에 평범한 마크다운으로 저장합니다.
- **원칙**
  - 모든 사실에 `[source | as-of]` 형식의 출처를 붙입니다.
  - 문서 간 충돌은 해소하지 않고 **충돌로 기록**합니다.
  - 갱신으로 무효화된 수치도 지우지 않고 **superseded로 표시**합니다.
- **예제 코퍼스**: 2024년 Squarespace / Permira 비공개화(take-private) 딜의 SEC EDGAR 공시입니다. 내부 문서 역할로 합성(synthetic) 파일 2개가 포함되며, 그중 하나는 회사 공시와 다른 기준의 EBITDA 추정치를 담고 있어 위키가 두 값을 분리해 보존하는지 확인할 수 있습니다.
- **적합한 분야**: M&amp;A 실사, 법률 discovery, 제품 문서 기반 고객 지원처럼 **천천히 변하는 문서를 반복 질의하는 업무**입니다.
- **실행 요건**: Python 3.11+, `anthropic` SDK 2.0+, Managed Agents 접근 권한(API 조직은 기본 활성화)이 필요합니다. 자체 문서는 `COOKBOOK_DOCS`에 출처가 찍힌 `.txt`로 넣으며, `kw.normalize_any`로 PDF·Word·Excel·PowerPoint·메일을 텍스트로 변환합니다.

### 2.1 EDGAR fetch (원문 준비 단계)

EDGAR fetch는 미국 SEC 공시 데이터베이스(EDGAR)에서 실제 공시 문서를 내려받아 텍스트로 변환하는 **준비 단계**입니다. 스크립트는 `fetch_data_room.py`이며, 위키를 만들기 전에 재료가 되는 원문을 모으는 일입니다. Karpathy 패턴으로 보면 `raw/` 층을 채우는 단계에 해당합니다([[Karpathy의 LLM Wiki 비교]] 참고).

**EDGAR란 무엇인가**

EDGAR(Electronic Data Gathering, Analysis, and Retrieval)는 미국 증권거래위원회(SEC)가 운영하는 기업 공시 시스템입니다. 상장사가 제출하는 서류가 모두 공개되어 누구나 무료로 받을 수 있습니다. 한국의 금융감독원 DART(전자공시시스템)와 같은 역할입니다.


| 서류       | 내용                        |
| -------- | ------------------------- |
| 10-K     | 연간 보고서                    |
| 10-Q     | 분기 보고서                    |
| 8-K      | 주요 사건 수시 공시(인수 합의 등)      |
| DEFM14A  | 합병 위임장 설명서(proxy)         |
| SC 13E-3 | 비공개화(going-private) 거래 공시 |


**EDGAR를 사용하는 이유**

- **실제 문서입니다.** 합성 데이터가 아닌 진짜 공시이므로 현실적인 난이도로 위키를 시험할 수 있습니다.
- **수치가 바뀌는 이력이 남아 있습니다.** 최초 제안가, 수정 합의, 최종 확정가처럼 같은 항목의 값이 문서마다 달라, 위키가 충돌과 무효화된 값(superseded)을 제대로 보존하는지 검증하기에 적합합니다.
- **라이선스 문제가 없습니다.** 공개 자료이므로 저장소에는 파일 대신 URL 목록(manifest)만 두고 사용자가 직접 받게 했습니다.

**처리 흐름**

```
manifest_<tier>.json (문서 URL 목록)
        │
        ▼
① fetch   : sec.gov에서 HTML 공시 다운로드 → data_room/raw/*.htm
        │
        ▼
② convert : HTML → 텍스트 변환 (표 구조 유지) → data_room/docs/*.txt
        │
        ▼
③ 출처 헤더 삽입 : [SOURCE: SEC EDGAR | form | filed | accession | url]
        │
        ▼
노트북이 docs/의 .txt를 읽어 Knowledge Wiki 구축
```

**코드의 주요 설계**


| 항목            | 내용                                  | 의미                                                      |
| ------------- | ----------------------------------- | ------------------------------------------------------- |
| User-Agent 필수 | `EDGAR_USER_AGENT="이름 이메일"`을 설정합니다  | SEC 정책상 연락처가 필요하며, 없으면 placeholder를 써서 속도 제한을 받을 수 있습니다 |
| 속도 제한 준수      | 요청마다 0.5초 대기합니다                     | EDGAR의 초당 10건 제한보다 충분히 낮게 유지합니다                         |
| 도메인 제한        | `https://www.sec.gov/` 외 URL은 거부합니다 | manifest가 조작되어도 다른 곳에서 파일을 받지 않습니다                      |
| 캐시            | URL이 같으면 다시 받지 않습니다                 | 반복 실행이 빠르고 SEC 서버 부담을 줄입니다                              |
| 표 보존          | 표 셀을 파이프 문자로 구분해 이어 붙입니다            | 재무제표가 텍스트로 바뀐 뒤에도 읽을 수 있습니다                             |
| 출처 헤더         | 파일 맨 앞에 서류 종류, 제출일, 접수번호, URL을 붙입니다 | 위키의 `[source / as-of]` 출처 표기가 여기서 시작됩니다                 |
| 티어 혼합 방지      | `docs/`에 다른 티어 파일이 있으면 중단합니다        | 같은 공시가 다른 이름으로 중복 구축되는 것을 막습니다                          |
| 외부 패키지 없음     | 표준 라이브러리만 사용합니다                     | `pip install` 없이 실행할 수 있습니다                             |


**실행 방법**

```bash
export EDGAR_USER_AGENT="Your-Name your-email@example.com"

python3 fetch_data_room.py --tier=core        # 공시 8건, 텍스트 2.8MB (공식 기록 실행, 기본값)
python3 fetch_data_room.py --tier=quickstart  # 짧은 공시 8건 (가장 저렴)
python3 fetch_data_room.py --tier=mini        # 26건, 약 0.5MB
python3 fetch_data_room.py --tier=standard    # 37건 (위임장, 공개매수 서류, 10-Q 추가)
python3 fetch_data_room.py --tier=full        # 딜 기간 전체 42건
python3 fetch_data_room.py --convert          # 다운로드 없이 raw/를 다시 텍스트로 변환
```

`build_manifest.py`는 EDGAR를 조회해 manifest를 새로 만드는 선택용 스크립트입니다. 기본 manifest가 저장소에 포함되어 있으므로 보통은 실행하지 않아도 됩니다. 다른 티어로 바꿀 때는 `data_room/docs`를 먼저 비워야 합니다.

**핵심 정리**

EDGAR fetch는 단순 다운로드가 아니라 **출처가 찍힌 원문(raw layer)을 만드는 단계**입니다. 이 단계에서 붙인 `[SOURCE: ... | filed: ... | accession: ...]` 헤더를 extractor가 읽어 위키의 모든 사실에 출처와 시점을 남깁니다. 따라서 위키의 신뢰성, 즉 출처 추적은 이 단계에서 출발합니다. 자체 문서로 위키를 만들 때도 `COOKBOOK_DOCS` 폴더의 각 파일 맨 앞에 비슷한 출처 헤더를 붙이는 것이 좋습니다.

출처: [fetch\_data\_room.py (anthropics/claude-quickstarts)](https://github.com/anthropics/claude-quickstarts/blob/main/managed-agents/knowledge-wiki/fetch_data_room.py)

## 3. 동작 구조

구축은 Managed Agents 세션 하나에서 **dynamic workflow 1회**로 실행됩니다.

```
[문서 배치] ─▶ Extractor (배치별 사실 추출, 빈 곳 표시)
                  │
                  ▼
              Resolver (상위 gap 보완)
                  │
                  ▼
              Analyzer (원문 대비 기록 내용 검증)
                  │
                  ▼
              Organizer (위키 전체 정리)
                  │
                  ▼
     [Knowledge Wiki in Memory Store]  ──(read-only mount)──▶  질의 에이전트 (질문당 세션 1개, 모든 사실 인용)
```


| 단계                             | 역할              | 기본 모델             |
| ------------------------------ | --------------- | ----------------- |
| Extractor / Analyzer 등 읽기 에이전트 | 문서 읽기·추출·검증     | Claude Haiku 5.5  |
| Lead 에이전트                      | 워크플로 지휘, 리포트 작성 | Claude Sonnet 5.5 |
| 질의 에이전트                        | 위키만 읽고 답변       | Claude Haiku 5.5  |


위키의 최신성 유지는 별도의 **dreaming 쿡북**(에이전트 대화 기록을 바탕으로 위키를 갱신)으로 이어집니다.

## 4. 벤치마크와 비용

공식 벤치마크는 21문항(정답 포함), 27회 실행, 판정 모델 2개로 구성되어 있습니다.


| 방식                 | 점수         | 답변당 비용  |
| ------------------ | ---------- | ------- |
| Haiku 5.5 + 위키     | 91.9 ± 0.7 | $0.0056 |
| Sonnet 5.5 + 원문 검색 | 92.8 ± 0.5 | $0.086  |
| Haiku 5.5 + 원문 직접  | 88.9 ± 0.6 | 비공개     |


- 작은 모델에 위키를 붙이면 큰 모델과의 점수 차가 약 **1점**이고, 비용은 약 **1/15**입니다.
- 같은 Haiku끼리 비교하면 위키를 쓸 때 약 **3점** 높습니다.
- 위키 구축비는 벤치마크 평균 약 **$19**입니다(기록된 core 티어 실행: 8개 공시, 2.8MB 텍스트, 23분, 약 $16).
- Sonnet 원문 검색 대비 약 **240개 질문**이면 구축비가 회수됩니다.
- 코퍼스 티어: `quickstart`(짧은 공시 8개), `core`(기본, 8개), `mini`(26개), `standard`(37개), `full`(42개)이 있습니다. core 외 티어는 실행 전에 정가 기준 추정 비용을 출력하고, 예산을 넘으면 중단합니다.

## 5. 공식 문서가 밝힌 한계

- **파일 크기 상한**: 메모리 스토어 파일 하나는 100KB까지입니다. 큰 코퍼스에서는 주요 엔티티 페이지와 `escalations.md`가 먼저 상한에 닿으므로 연결된 여러 파일로 나눠야 합니다.
- **공유 페이지 덮어쓰기**: 여러 에이전트가 공유 페이지에 직접 쓰기 때문에 서로 덮어쓰는 일이 생깁니다. 가장 붐비는 엔티티 페이지에서는 기록된 줄의 **약 5%가 내용을 잃습니다**. Anthropic은 서로 다른 문서의 수치가 한 페이지에 모여 불일치를 잡을 수 있다는 이점 때문에 이를 감수한다고 설명합니다.
- **보안 주의**: 상대방이 보낸 Office 파일은 신뢰할 수 없는 입력이므로 컨테이너나 격리된 환경에서 변환해야 합니다.
- **데이터 위치**: Managed Agents 메모리 스토어는 Anthropic 측에 저장되므로 ZDR(Zero Data Retention) 대상이 아닙니다. 데이터 주권이 중요하면 클라이언트 측 메모리 도구를 검토해야 합니다.

## 6. 커뮤니티 반응

**Karpathy LLM Wiki 패턴의 확산**

- TikTok @nicksaraevdaily는 claude-obsidian, llm\_wiki(22K stars), obsidian-skills 등 Obsidian 기반 "세컨드 브레인" 레포 7개를 소개했습니다(합계 136K+ stars).
- Instagram @hasantoxr 릴스는 MCP 서버를 함께 제공해 Claude Code가 질의할 수 있는 오픈소스 위키 도구를 소개했고, 댓글이 235개 달렸습니다.

> "It reads your docs once and builds a real wiki, interlinked pages, knowledge graph, and every page cites its source." — @hasantoxr (Instagram)

**주요 반론: 최신성**

> "Respectful counterpoint: a wiki built once goes stale when the docs change. For teams, retrieval was never the hard part; knowing what's still true is." — @final.jaypeg (Instagram 댓글)

Anthropic이 적용 대상을 "천천히 변하는 코퍼스"로 한정한 것도 같은 맥락입니다.

**실무 적용의 어려움**

- r/ClaudeAI에는 PPT·Excel·채팅 같은 지저분한 부서 자료로 LLM 위키를 만든 뒤 "어떻게 하면 Claude가 실제 팀원처럼 쓰게 할 수 있느냐"를 묻는 글이 올라왔습니다.

**아시아권 확산**

- XiaoHu.AI는 "시험 전에 쪽수를 표시한 요약 노트를 만들어 두고, 시험에서는 노트만 보는 방식"에 비유했습니다.
- r/AIFromChina에도 "Claude Open-Sources Official Knowledge Wiki" 글이 공유되었습니다.

## 7. 팀 KB와 권한 이슈

dev.to의 CoDNA 글은 Claude·ChatGPT·Codex가 하나의 마크다운 KB를 MCP 서버로 함께 쓰는 구조에서 **사람별 권한**을 다룹니다. 댓글에서 나온 실무 포인트는 다음과 같습니다.

> "A useful permission regression test is to revoke access after a document has already appeared in search, then check both search results and direct reads with the same token." — kolmopdf (dev.to)

> "How does offboarding work for tokens that are already out? If the server only checks the JWT signature and expiry, someone removed in the IdP keeps reading until their token runs out. Do you introspect, or just keep lifetimes short?" — x1y1co (dev.to)

Cognito / Entra ID 기반 MCP 게이트웨이(AgentCore Gateway) 구성과 직접 맞닿는 주제이므로, 위키를 팀 단위로 운영할 때는 **토큰 introspection 또는 짧은 수명**, 그리고 **인덱스 권한 회귀 테스트**를 설계에 포함해야 합니다.

## 8. 핵심 패턴 요약

1. **빌드 타임 증류**: 문서 간 추론을 질의마다 반복하지 않고 한 번만 수행합니다.
2. **출처·충돌 보존**: 모든 사실에 출처와 시점을 붙이고, 충돌과 무효화된 값을 기록합니다.
3. **모델 티어링**: 구축·리드는 Sonnet, 읽기·질의는 Haiku로 나눠 질의 비용을 약 1/15로 줄입니다.
4. **질의량이 클수록 유리**: 손익분기점은 약 240문항이며, 같은 엔티티와 지표를 반복해서 묻는 업무일수록 이득이 큽니다.
5. **최신성 유지가 미해결 과제**: 커뮤니티의 주된 반론이며, Anthropic은 dreaming 쿡북으로 대응합니다.

## 9. 조사 범위의 한계

- X/Twitter는 연결되지 않아 조사에서 제외되었습니다.
- GitHub 토큰이 없어 저장소 이슈·PR은 확인하지 못했습니다.
- YouTube는 이번 기간 검색 결과가 0건이었습니다.
- 엔진이 Claude 일반 화제(사보타주 논란, 보안 차단 등)도 함께 수집했으나 본 노트에서는 주제와 관련된 내용만 정리했습니다.

## 10. 후속 검토 아이디어

- Knowledge Wiki vs Bedrock Knowledge Base vs AWS Context 비교표를 작성합니다. 단일 소스 반복 질의에는 위키나 KB가, 다중 소스 종합 추론에는 AWS Context가 적합한지 검증합니다.
- 100KB 파일 상한과 약 5% 덮어쓰기 손실을 피하는 설계(페이지 분할, 엔티티별 단일 writer, append-only 로그 후 병합)를 검토합니다.
- 현재 vault(ob-note) 자체를 LLM Wiki 형태(index·log·출처 표기)로 운영하는 방안을 검토합니다.

## 11. 출처

- [anthropics/claude-quickstarts — knowledge-wiki](https://github.com/anthropics/claude-quickstarts/tree/main/managed-agents/knowledge-wiki)
- [BigGo Finance — Anthropic Open-Sources Knowledge Wiki](https://finance.biggo.com/news/35a62fcc-5f69-4e33-b125-37f9ff24fe77)
- [JIN (Medium) — Why Anthropic Wants Agents to Stop Re-Reading the Same Documents](https://jinlow.medium.com/why-anthropic-wants-agents-to-stop-re-reading-the-same-documents-e59a82ad0f57)
- [XiaoHu.AI — Claude Managed Agents Knowledge Wiki](https://xiaohu.ai/article/claude-managed-agents-knowledge-wiki)
- [Claude's Memory Store — Learning](https://sarthak-r.github.io/learning/lessons/claude-memory.html)
- [Claude Code HQ — LLM Wiki Playbook](https://www.claudecodehq.com/playbooks/llm-wiki)
- [TikTok @nicksaraevdaily — 7 GitHub repos for Claude second brain](https://www.tiktok.com/@nicksaraevdaily/video/7714295822640336167)
- [Instagram @hasantoxr — Wiki second brain](https://www.instagram.com/reel/DgkXMWShjFe/)
- [r/ClaudeAI — Built an LLM wiki for my department](https://www.reddit.com/r/ClaudeAI/comments/1y9aska/built_an_llm_wiki_for_my_department_messy/)
- [r/AIFromChina — Claude Open-Sources Official Knowledge Wiki](https://www.reddit.com/r/AIFromChina/comments/1ycjb3j/claude_opensources_official_knowledge_wiki/)
- [dev.to CoDNA — One knowledge base under Claude, ChatGPT and Codex](https://dev.to/codna/one-knowledge-base-under-claude-chatgpt-and-codex-what-building-an-mcp-server-with-per-person-2oio)
