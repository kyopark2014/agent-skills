---
name: youtube-advisor
description: >
  YouTube 링크의 자막(script)을 가져와 영어와 한국어 Markdown 스크립트를 항상 만들고 내용을 요약·설명·분석하며, 영상에 나오는 새로운 용어나 중요한
  최근 뉴스는 웹 검색으로 보충 설명하는 skill입니다. 사용자가 youtube.com / youtu.be 링크를 주면서
  "요약해줘", "설명해줘", "무슨 내용이야", "분석해줘", "핵심만 정리", "스크립트 뽑아줘", "자막", "이 영상 어때?" 등을
  요청하거나, 링크만 붙여넣고 내용을 물을 때 사용하세요. AWS 클라우드 IP에서 YouTube 차단을 피하도록
  프록시/호스팅 API fallback을 지원합니다.
---

# youtube-advisor

YouTube 영상의 자막을 가져와 **영어·한국어 스크립트 Markdown 생성 → 요약 → 용어·뉴스 보충 검색 → 설명**까지 수행합니다. 스크립트는 채팅에 쏟아내지 않고 Markdown 파일로 저장한 뒤 Markdown viewer로 보여줍니다.

## MCP 우선

`youtube-advisor` MCP가 연결되어 있으면 Bash 스크립트 대신 MCP 도구를 사용하세요.
상세 규칙은 `get_skill_instructions(plugin_name="base", skill_name="my-youtube-advisor")`로 MCP skill을 로드합니다.

| Tool | Purpose |
| --- | --- |
| `get_transcript` | YouTube URL 자막 조회. 영어·한국어가 모두 있으면 `markdown`을 반환. |
| `show_translation_blocks` | `pending_translation`일 때 번역할 원문 블록 구간 조회. |
| `render_transcript` | 빠진 언어의 번역을 적용해 영어+한국어 `markdown`을 완성. |

완성된 `markdown`을 `{ARTIFACTS_DIR}/<video_id>.md`에 저장하고 `upload_file_to_s3`의 View URL로 Markdown viewer를 제공합니다. 채팅에 스크립트 전문을 붙이지 않습니다.

MCP가 없을 때만 아래 로컬 스크립트 워크플로를 사용합니다.

## 스크립트 위치

`skills/youtube-advisor/scripts/get_transcript.py` (application working directory 기준).
**항상 전체 경로**를 사용하세요. 의존성: `pip install -U "youtube-transcript-api>=1.2.4"` (구버전 1.0.x는 YouTube 응답 변경으로 `ParseError`가 납니다. 이 오류가 나면 먼저 업그레이드하세요)

## 워크플로

### 1. 스크립트 Markdown 만들기 (기본 동작)

```bash
python skills/youtube-advisor/scripts/get_transcript.py "<URL>" --md "{ARTIFACTS_DIR}/<video_id>.md"
```

`ARTIFACTS_DIR`은 시스템 프롬프트에 나온 절대 경로입니다. 스크립트는 영상의 **실제 자막 트랙**을 보고 영어·한국어 Markdown을 만듭니다(30초 단위 블록, 시간은 영상의 해당 지점 링크).

스크립트 Markdown에는 **영어와 한국어를 항상** 넣습니다. 시간대별로 `**EN**`과 `**KO**`를 함께 씁니다.

| 영상의 자막 | 결과 Markdown |
| --- | --- |
| 영어 + 한국어 | 영어와 한국어 둘 다 (시간대별 정렬) |
| 한국어만 | 한국어 원문 + 영어 번역 |
| 영어만 | 영어 원문 + 한국어 번역 |
| 그 외 언어만 | 영어 번역 + 한국어 번역 |

결과 JSON의 `pending_translation`, `missing_langs`, `translate_to`, `transcripts.ko`·`transcripts.en`, `markdown`, `title`, `channel`, `duration_sec`, `route`를 읽습니다. `ok: false`면 "오류 처리"를 따르고 자막을 지어내지 마세요.

**`pending_translation: true`이면** 빠진 언어를 당신이 번역합니다(YouTube 자동 번역은 클라우드 IP에서 막혀서 쓰지 않습니다). `translate_to`가 `en`이면 영어, `ko`이면 한국어, `en,ko`이면 둘 다 번역합니다.

```bash
# 1) 40블록씩 읽는다
python skills/youtube-advisor/scripts/get_transcript.py --show "<blocks_file>" --range 0-39
# 2) 번역한 문자열 리스트를 JSON으로 저장 (블록 순서·개수 그대로): {ARTIFACTS_DIR}/tr1.json  → ["…", "…"]
#    다음 구간(40-79 …)도 같은 방식으로 tr2.json …
#    영어와 한국어가 모두 빠졌으면 한국어는 --translations, 영어는 --translations-en
# 3) 모두 합쳐 렌더링
python skills/youtube-advisor/scripts/get_transcript.py --render "<blocks_file>" \
    --translations {ARTIFACTS_DIR}/tr1.json {ARTIFACTS_DIR}/tr2.json --md "{ARTIFACTS_DIR}/<video_id>.md"
```

번역 원칙: 의미를 살린 자연스러운 번역, 고유명사·제품명·코드는 원문 유지, 자동 자막의 명백한 오타는 문맥으로 교정, 블록 개수는 반드시 일치(다르면 오류가 납니다). 문서에 번역 안내가 자동으로 들어갑니다.

MCP를 쓰는 경우 `get_transcript` / `render_transcript` 결과의 `markdown`을 `write_file`로 `{ARTIFACTS_DIR}/<video_id>.md`에 저장합니다. `pending_translation`이면 번역을 끝낸 뒤의 `markdown`만 저장합니다.

### 1-1. Markdown viewer로 보기

영어·한국어 스크립트 Markdown을 만든 뒤 **항상** viewer 링크를 제공합니다. 사용자에게 열지 묻지 않습니다.

- `upload_file_to_s3`로 `{ARTIFACTS_DIR}/<video_id>.md`를 올리고(키: `{user_id}/artifacts/...`), 돌려받은 **View URL**을 링크로 제공합니다. `.md` View URL은 Markdown viewer로 열립니다.
- 답변에는 `스크립트: [Markdown viewer로 보기](View URL)`를 넣습니다.
- 채팅에는 스크립트 전문을 붙이지 않고, 요약과 링크만 보여줍니다. 사용자가 일부 구간을 요청하면 그 구간만 인용합니다.
- 업로드 도구가 없으면 로컬 경로를 알려주고 그 사실을 밝힙니다.

### 2. 내용 파악

자막을 끝까지 읽고 다음을 정리합니다.
- 영상의 주제·화자·핵심 주장과 흐름(챕터 단위, 타임스탬프 포함)
- 자동 생성 자막(`auto_generated: true`)은 고유명사·기술 용어가 틀리게 전사되는 일이 많습니다. 문맥으로 교정하고, 확신이 없으면 "자막상 ~로 표기됨"이라고 밝힙니다.

### 3. 검색으로 보충 (필수 판단 단계)

다음에 해당하면 **검색 도구로 확인한 뒤** 설명에 추가합니다. 도구 우선순위: `tavily-search` skill
(`python skills/tavily-search/scripts/search.py "<질의>" --max-results 5`) → 사용 가능한 다른 웹 검색 도구.
- **새로운/낯선 용어·제품·모델·논문·프로젝트 이름** (자막 지식만으로 정의가 불확실한 것)
- **최근 뉴스·발표·출시·수치**가 언급되었거나 영상의 주장이 최신 사실에 좌우되는 경우
- 영상의 게시 시점 이후 **상황이 바뀌었을 가능성**(버전, 가격, 정책 등)

규칙:
- 검색은 용어/뉴스 **3~5개 이내**로 선별합니다(핵심 위주). 질의에는 영상 제목이나 사용자 개인정보를 넣지 않고 용어만 넣습니다.
- 검색으로 확인한 내용은 영상 내용과 **구분**해서 표시하고 출처 URL을 답니다. 확인하지 못한 것은 "확인 못 함"이라고 씁니다.
- 영상의 주장이 검색 결과와 어긋나면 그 점을 지적합니다.

### 4. 답변 형식

사용자가 특별히 요청하지 않으면 다음 구조로 한국어로 답합니다. 요약 근거는 1단계 JSON의 `transcript`입니다.

```
## <영상 제목> — <채널>
(길이, 자막 언어/자동생성 여부)
스크립트: [Markdown viewer로 보기](View URL)

### 한 줄 요약
### 핵심 내용        ← 흐름 순서, [m:ss] 타임스탬프
### 용어·배경 보충   ← 용어: 설명 (출처)
### 최근 소식        ← 관련 최신 뉴스 (출처, 날짜)
### 생각해볼 점      ← 한계, 주장의 검증 필요 부분 (필요할 때만)
```

사용자가 "짧게", "3줄로", "이 부분만" 등을 요청하면 그에 맞춰 줄이고 위 구조를 강요하지 않습니다.
후속 질문에는 이미 가져온 자막과 만든 Markdown을 재사용합니다(다시 가져오지 않음).

## AWS 환경 설정 (차단 회피)

YouTube는 AWS/GCP 등 데이터센터 IP를 자주 차단합니다(`RequestBlocked`, `IpBlocked`). 스크립트는 설정된 경로를 순서대로 시도합니다.

| 순서 | 경로 | 설정 환경변수 | 비고 |
| --- | --- | --- | --- |
| 1 | 직접 요청 | 없음 | 로컬·일부 IP에서만 성공 |
| 2 | 주거용(residential) 프록시 | `WEBSHARE_PROXY_USERNAME` + `WEBSHARE_PROXY_PASSWORD` 또는 `YT_PROXY_URL` (`http://user:pass@host:port`) | 클라우드에서 가장 안정적. **데이터센터 프록시는 같이 차단됨 — residential 사용** |
| 3 | Supadata 호스팅 API | `SUPADATA_API_KEY` | 프록시 운영 없이 쓰는 대안(유료/무료 한도 있음) |

- 비밀값은 환경변수 또는 Secrets Manager `supadataapikey`로만 주입합니다. 프로세스 env가 비어 있으면 이 Secret을 읽습니다. 코드·SKILL.md·로그에 키 값을 쓰지 않습니다.
- 어떤 경로가 성공했는지 결과의 `route` 필드에 나옵니다.

## 오류 처리

- `ok: false` + 차단 의심: 위 환경변수가 설정됐는지 확인하고, 사용자에게 어떤 설정이 필요한지 알립니다. 자막 내용을 추측해서 요약하지 않습니다.
- 자막 없음/비활성: 자막이 없는 영상은 이 skill로 처리할 수 없다고 알립니다(음성 전사는 별도 서비스 필요).
- 비공개·삭제·연령 제한 영상: 접근 불가라고 보고합니다.
- 라이브러리 미설치: `pip install youtube-transcript-api` 후 재시도합니다.
