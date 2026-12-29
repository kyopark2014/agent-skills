# Tool Search: 입력 context 관리

선택한 MCP 서버의 tool schema를 매 호출마다 모두 보내면 입력 token이 수만 개까지 늘어납니다. 이 문서는 이 레포의 tool search 구현을 설명하고, Claude Code, Codex와 비교합니다.

외부 도구의 동작은 2026-12-29에 확인한 내용입니다.

## 이 레포의 동작

구현은 [application/tool_search.py](application/tool_search.py)에 있습니다.

1. **분리:** `ALWAYS_CORE` 8개와 `search_tools`만 처음부터 context에 넣고, 나머지는 모두 지연(deferred)시킵니다.
   - `execute_code`, `bash`, `write_file`, `read_file`, `grep`, `get_skill_instructions`, `get_current_time`, `recall_memory`
2. **안내:** system prompt의 `## Tool Search` 항목에 서버별 지연 tool 이름을 나열합니다.
3. **검색:** 모델이 `search_tools(query=..., server=...)`를 호출합니다.
4. **로드:** 다음 모델 호출부터 찾은 tool을 쓸 수 있습니다. 방식은 API 경로에 따라 다릅니다.
   - **Bedrock Claude, InvokeModel (기본):** 모든 tool을 `defer_loading`으로 미리 보내고, 검색 결과를 `tool_reference`로 바꿔 보냅니다.
   - **그 외 (Converse, GPT, Kimi 등):** 찾은 tool을 `bind_tools` 목록 뒤에 추가합니다.
5. **복원:** 로드 목록은 대화 기록에 있는 검색 결과의 `LOADED_TOOLS:` 줄에서 읽습니다. LangGraph State는 바꾸지 않습니다.

`ToolNode`는 모든 tool을 갖고 있으므로, 모델이 검색을 건너뛰고 지연 tool을 호출해도 실행됩니다.

| 설정 | 기본값 | 의미 |
|---|---|---|
| `TOOL_SEARCH_ENABLED` | `1` | `0`이면 끕니다 |
| `TOOL_SEARCH_MIN_DEFERRED` | `15` | 지연 tool이 이 수 이상일 때만 동작합니다 |

## 구현

### 전체 흐름

```mermaid
flowchart TD
  A[chat.py: tool_search.apply] -->|core와 deferred 분리| B[system prompt에 지연 tool 이름 추가]
  B --> C[call_model: 로드 목록 복원]
  C --> D{Bedrock Claude InvokeModel?}
  D -->|예| G[native_tools + as_tool_references]
  D -->|아니오| H[visible_tools]
  G --> E[bind_tools 후 모델 호출]
  H --> E
  E -->|search_tools 호출| F[ToolNode: 검색 결과에 LOADED_TOOLS 기록]
  F --> C
```

| 함수 | 위치 | 역할 |
|---|---|---|
| `apply`, `partition` | `tool_search.py` | tool을 core와 지연으로 나누고 `search_tools`를 만듭니다 |
| `catalog_hint` | `tool_search.py` | system prompt에 넣을 지연 tool 목록을 만듭니다 |
| `make_search_tool`, `_score` | `tool_search.py` | 지연 tool을 검색합니다 |
| `discovered_from_messages` | `tool_search.py` | 대화 기록에서 로드 목록을 복원합니다 |
| `native_tools`, `as_tool_references` | `tool_search.py` | InvokeModel 경로의 tool 목록과 검색 결과를 만듭니다 |
| `visible_tools`, `with_cache_breakpoint` | `tool_search.py` | 그 외 경로의 tool 목록을 만듭니다 |
| `call_model` | `langgraph_agent.py` | 매 모델 호출마다 위 함수를 적용합니다 |

### 1. core와 지연 tool 분리

항상 bind할 tool은 이름으로 고정합니다. 서버 크기와 상관없이 나머지는 모두 지연시킵니다.

```python
ALWAYS_CORE = frozenset(
    {
        "execute_code",
        "bash",
        "write_file",
        "read_file",
        "grep",
        "get_skill_instructions",
        "get_current_time",
        "recall_memory",
    }
)

DEFAULT_MIN_DEFERRED = 15
```

`apply`는 기능이 켜져 있고 지연 tool이 충분히 많을 때만 동작합니다. `partition`으로 나눈 뒤 다음을 실행합니다.

```python
if not is_enabled():
    return tools, None, ""
if len(deferred) < min_deferred():
    logger.info(
        "tool_search: not activated (deferred=%s < %s)", len(deferred), min_deferred()
    )
    return tools, None, ""

search_tool = make_search_tool(deferred, tool_servers)
ts_cfg = {
    "core": [t.name for t in core] + [SEARCH_TOOL_NAME],
    "deferred": [t.name for t in deferred],
}
logger.info("tool_search: activated, deferred=%s", ts_cfg["deferred"])
return [*tools, search_tool], ts_cfg, catalog_hint(deferred, tool_servers)
```

반환하는 `tools`에는 지연 tool도 모두 들어 있습니다. 이 목록으로 `ToolNode`를 만들기 때문에, 모델이 검색 없이 지연 tool을 호출해도 실행됩니다. 줄어드는 것은 모델의 context에 들어가는 tool 정의입니다.

`chat.py`에서는 `apply`를 호출하고 안내문을 system prompt 뒤에 붙입니다.

```python
tools, tool_search_cfg, tool_search_hint = tool_search.apply(tools, mcp_tool_servers)
if tool_search_hint:
    system_prompt = system_prompt + "\n" + tool_search_hint
```

### 2. 지연 tool 안내

모델이 무엇을 검색할 수 있는지 알 수 있도록, 서버별 tool 이름만 system prompt에 넣습니다. schema와 설명은 넣지 않습니다.

```python
def catalog_hint(deferred: list, tool_servers: dict[str, str]) -> str:
    """System-prompt section listing what ``search_tools`` can load."""
    groups: dict[str, list[str]] = defaultdict(list)
    for t in deferred:
        groups[tool_servers.get(t.name) or "builtin"].append(t.name)
    lines = [
        "## Tool Search",
        "아래 tool은 context 절약을 위해 지연 로드됩니다. 사용하기 전에 "
        f'{SEARCH_TOOL_NAME}(server="서버명") 또는 {SEARCH_TOOL_NAME}(query="키워드")로 '
        "먼저 로드한 뒤 호출하세요. 로드한 tool은 이후 계속 사용할 수 있습니다.",
    ]
    for server in sorted(groups, key=lambda s: (s == "builtin", s)):
        names = groups[server]
        lines.append(f"- {server} ({len(names)}): {', '.join(names)}")
```

### 3. 검색

`search_tools`는 서버 이름만 주면 그 서버의 tool을 최대 25개, query를 주면 점수가 높은 tool을 최대 8개 고릅니다.

```python
if not q_tokens and server_known:
    picked = pool[:MAX_SERVER_LOAD]
elif q_tokens:
    scored = [(_score(t, _server_of(t), q_tokens), i, t) for i, t in enumerate(pool)]
    scored = [x for x in scored if x[0] > 0]
    scored.sort(key=lambda x: (-x[0], x[1]))
    picked = [t for _, _, t in scored[:DEFAULT_SEARCH_LIMIT]]
else:
    picked = []
```

결과의 첫 줄에 로드한 tool 이름을 기록합니다. 이 줄이 다음 단계에서 상태 역할을 합니다.

```python
names = [t.name for t in picked]
lines = [f"{LOADED_MARKER} {', '.join(names)}"]
```

점수는 tool 이름, 서버 이름, 인자 이름, 설명에서 각각 계산합니다.

```python
def _score(tool, server: str, query_tokens: list[str]) -> int:
    name_t = set(_tokens(tool.name))
    server_t = set(_tokens(server))
    desc_t = set(_tokens(tool.description or ""))
    arg_t = {tok for a in _arg_names(tool) for tok in _tokens(a)}
    score = 0
    for q in query_tokens:
        if q in name_t:
            score += 3
        elif any(q in n for n in name_t):
            score += 2
        if q in server_t:
            score += 2
        if q in arg_t:
            score += 1
        if _in_description(q, desc_t):
            score += 1
    return score
```

#### 한국어 매칭

한국어는 조사와 어미가 단어 뒤에 붙고(`날씨를`) 합성어를 만듭니다(`단기예보`). 단어 전체를 비교하면 대부분 놓치므로 두 가지를 적용했습니다.

```python
def _tokens(text: str) -> list[str]:
    # Latin and Hangul are split apart so that "s3에" yields "s3".
    return re.findall(r"[a-z0-9]+|[가-힣]+", (text or "").lower())


def _in_description(q: str, desc_tokens: set[str]) -> bool:
    """Exact word match; Hangul words also match on their first two syllables.

    Korean attaches particles and endings to the end of a word ("날씨를") and
    builds compounds ("단기예보"), so whole-word matching misses most queries.
    """
    if q in desc_tokens:
        return True
    if len(q) < 2 or not "가" <= q[0] <= "힣":
        return False
    return any(q[:2] in d for d in desc_tokens)
```

- 한글과 영문, 숫자를 따로 나눠 `s3에`에서 `s3`를 얻습니다.
- 설명은 한글 단어의 앞 두 글자로도 매칭합니다.

설명이 `도시의 날씨를 조회합니다. Get weather.`인 `get_weather`(서버 `korea-weather`)의 점수입니다.

| query | 수정 전 | 수정 후 |
|---|---|---|
| `weather` | 6 | 6 |
| `날씨를` | 1 | 1 |
| `날씨` | 0 | 1 |
| `서울 날씨 알려줘` | 0 | 1 |
| `forecast` | 0 | 0 |

형태소 분석이 아니므로 `알려줘` 같은 일반 단어가 관련 없는 설명에 점수를 줄 수 있습니다. 영어로만 작성된 설명은 한국어 query로 찾지 못합니다.

### 4. 로드 목록 복원

LangGraph State에 필드를 추가하지 않고, 대화 기록의 `search_tools` 결과에서 `LOADED_TOOLS:` 줄을 읽습니다. 다른 tool의 출력에 같은 문자열이 있어도 무시합니다. 두 API 경로 모두 이 함수를 씁니다.

```python
def _loaded_names(msg) -> list[str]:
    """Names on the marker line of one ``search_tools`` result, else ``[]``."""
    if not isinstance(msg, ToolMessage):
        return []
    if getattr(msg, "name", None) not in (None, SEARCH_TOOL_NAME):
        return []
    content = msg.content
    if isinstance(content, list):
        content = "\n".join(
            str(c.get("text", "")) if isinstance(c, dict) else str(c) for c in content
        )
    if not isinstance(content, str):
        return []
    m = _MARKER_RE.search(content)
    if not m:
        return []
    return [n.strip() for n in m.group(1).split(",") if n.strip()]
```

```python
def discovered_from_messages(messages: list, deferred_names) -> list[str]:
    """Names loaded by earlier ``search_tools`` calls, in first-seen order."""
    allowed = set(deferred_names)
    seen: list[str] = []
    for msg in messages or []:
        for name in _loaded_names(msg):
            if name in allowed and name not in seen:
                seen.append(name)
    return seen
```

State에는 압축 전 기록이 남아 있으므로, 모델에 보내는 대화를 압축해도 로드 목록은 유지됩니다. 다만 InvokeModel 경로에서 모델이 그 tool을 계속 볼 수 있는지는 별개입니다(5번 참고).

### 5. InvokeModel 경로: `defer_loading`과 `tool_reference`

Bedrock Claude를 InvokeModel로 호출할 때는 API의 지연 로드를 씁니다. `tools` 배열이 처음부터 끝까지 같으므로, tool을 로드해도 cache가 유지됩니다.

모든 tool을 보내되 core가 아닌 tool에는 `defer_loading`을 붙입니다. 이 tool들은 로드되기 전까지 context에 들어가지 않습니다. cache breakpoint는 지연되지 않은 마지막 tool에 둡니다.

```python
def native_tools(all_tools: list, ts_cfg: dict, cache_control: dict) -> list[dict]:
    """Every tool in Anthropic format, the deferred ones with ``defer_loading``.

    The list is the same on every call, so loading a tool does not touch the
    cached prefix. The breakpoint goes on the last tool that is not deferred.
    """
    from langchain_aws.function_calling import convert_to_anthropic_tool

    core_names = set(ts_cfg["core"])
    by_name = {t.name: t for t in all_tools}  # the API rejects duplicate names
    core = [dict(convert_to_anthropic_tool(t)) for n, t in by_name.items() if n in core_names]
    deferred = [
        {**convert_to_anthropic_tool(t), "defer_loading": True}
        for n, t in by_name.items()
        if n not in core_names
    ]
    if core:
        core[-1]["cache_control"] = dict(cache_control)
    return [*core, *deferred]
```

모델에 보내기 직전에 `search_tools` 결과를 `tool_reference` block으로 바꿉니다. API가 이 block을 tool 정의로 확장합니다.

```python
def as_tool_references(messages: list, history: list, ts_cfg: dict) -> list:
    """Model view in which ``search_tools`` results are ``tool_reference`` blocks.

    ``history`` is the unmodified State, so a result that was cleared or capped
    in ``messages`` still loads its tools. State itself keeps the text form,
    which the Converse path and ``discovered_from_messages`` read.
    """
    deferred = set(ts_cfg["deferred"])
    loaded = {}
    for msg in history:
        # A tool that is no longer selected must not be referenced (API error).
        names = [n for n in _loaded_names(msg) if n in deferred]
        if names:
            loaded[msg.tool_call_id] = names
    out = []
    for msg in messages:
        if isinstance(msg, ToolMessage) and msg.tool_call_id in loaded:
            refs = [{"type": "tool_reference", "tool_name": n} for n in loaded[msg.tool_call_id]]
            msg = ToolMessage(content=refs, tool_call_id=msg.tool_call_id)
        out.append(msg)
    return out
```

- State에는 텍스트 결과가 그대로 남습니다. 그래서 `call_model`의 문자열 변환을 거친 뒤 마지막에 바꾸고, Converse 모델로 전환해도 같은 기록을 씁니다.
- 검색 결과가 정리(clear)되어도 원본 기록에서 tool 이름을 읽습니다.
- 지금 선택되지 않은 tool은 참조하지 않습니다. `tools`에 없는 tool을 참조하면 API 오류가 납니다.
- 압축으로 검색 결과 자체가 사라지면 `tool_reference`도 사라집니다. 지난 tool 호출 기록이 있어도 요청은 성공하며, 다시 쓰려면 모델이 검색해야 합니다.

### 6. 그 외 경로: bind 목록 구성

core를 먼저 두고, 로드한 tool은 발견한 순서대로 뒤에 붙입니다.

```python
core_names = set(ts_cfg["core"])
by_name = {t.name: t for t in all_tools}
out = [t for t in all_tools if t.name in core_names]
for name in discovered:
    t = by_name.get(name)
    if t is not None and name not in core_names:
        out.append(t)
return out
```

Bedrock Claude를 Converse로 호출하면(guardrail 사용) `tools → system → messages` 순서의 cache 중 뒤쪽을 다시 써야 합니다. 그래서 **마지막 core tool(`search_tools`) 바로 앞**에 `cachePoint`를 하나 둡니다. 마지막 core tool 뒤에 두면, 뒤에 tool이 추가될 때 읽히지 않았습니다(`read=0`).

```python
def with_cache_breakpoint(tools: list, ts_cfg: dict, cache_control: dict) -> list:
    """Converse only: copy of ``tools`` with a ``cachePoint`` inside the core.

    Loading a tool changes the tools array and so misses the later breakpoints.
    This one lets the core tool definitions still be read from the Claude cache.
    It goes before the last core tool (``search_tools``): on Bedrock, a breakpoint
    on the last tool of a request was not read back once more tools followed it.
    """
    core_names = set(ts_cfg["core"])
    end = sum(1 for t in tools if t.name in core_names) - 1
    if end < 1:
        return tools
    point = {"type": "default"}
    ttl = cache_control.get("ttl")
    if ttl and ttl != "5m":
        point["ttl"] = ttl
    return [*tools[:end], {"cachePoint": point}, *tools[end:]]
```

### 7. 경로 선택

`call_model`은 매 호출마다 로드 목록을 복원한 뒤 경로를 고릅니다. LLM gateway를 쓰거나 Claude가 아닌 모델은 `visible_tools` 결과를 그대로 bind합니다.

```python
bind_list = tools
native_tool_search = False
if tools and ts_cfg and use_bedrock_cache and active_model_type == "claude":
    import tool_search
    from langchain_aws import ChatBedrockConverse

    if isinstance(chatModel, ChatBedrockConverse) or getattr(
        chatModel, "beta_use_converse_api", False
    ):
        bind_list = tool_search.with_cache_breakpoint(
            tools, ts_cfg, PROMPT_CACHE_CONTROL
        )
    else:
        # InvokeModel: send every tool with defer_loading; search results
        # become tool_reference blocks just before the call.
        native_tool_search = True
        bind_list = tool_search.native_tools(
            cfg["tools"], ts_cfg, PROMPT_CACHE_CONTROL
        )
model = chatModel.bind_tools(bind_list) if bind_list else chatModel
```

```python
if native_tool_search:
    messages = tool_search.as_tool_references(messages, raw, ts_cfg)
```

### 8. 테스트

[application/test_tool_search.py](application/test_tool_search.py)는 분리 규칙, 검색, 로드 목록 복원, 한국어 매칭, 두 경로의 요청 본문을 확인합니다. 마지막 항목은 Bedrock client의 호출을 가로채 실제 요청 본문을 검사합니다.

```bash
python3 -m pytest -q application/test_tool_search.py
```

### 9. Bedrock 실측 (2026-12-29)

us-west-2에서 agent graph를 실행했습니다. 날씨 tool과 지연 tool은 실제 MCP 대신 stub을 썼고, core는 내장 tool 6개와 `search_tools`입니다.

`claude-sonnet-5`로 날씨 tool과 drive tool을 차례로 로드했을 때의 `cache read / write`입니다.

| 호출 | InvokeModel (`defer_loading`) | Converse (tool 추가) |
|---|---|---|
| 첫 호출 | 0 / 2,806 | 0 / 2,707 |
| 날씨 tool 로드 직후 | **2,806 / 267** | 1,991 / 1,105 |
| 후속 질문 | 3,141 / 51 | 3,164 / 55 |
| drive tool 로드 직후 | **3,239 / 1,201** | 1,991 / 3,018 |

- InvokeModel은 로드 직후에도 이전 cache를 전부 읽고, 새로 로드한 정의와 새 메시지만 씁니다. Converse는 core 일부만 읽고 system과 대화를 다시 씁니다.
- `claude-sonnet-5-5`도 InvokeModel 경로에서 같은 양상이었습니다. `claude-haiku-4-5`는 tool 로드와 답변은 동작했지만, 요청이 최소 cache 길이보다 짧아 cache를 쓰지 않았습니다.
- `info.py`의 Claude 모델 중 호출 가능한 15개는 `defer_loading`과 `tool_reference` 요청(`invoke_model` 직접 호출)을 받아 지연 tool을 호출했습니다. `claude-opus-4-5`, `claude-sonnet-4-5`는 계정에서 Legacy로 호출이 막혀 확인하지 못했습니다.
- `get_skill_instructions`와 `recall_memory`는 실측에 넣지 않았습니다. 웹 UI를 통한 실행은 확인하지 않았습니다.

## Claude Code, Codex와의 비교

가장 큰 차이는 **검색으로 찾은 tool 정의를 요청의 어디에 넣느냐**입니다. Claude Code와 Codex는 대화 기록 뒤쪽에 붙입니다. 이 레포는 Bedrock Claude InvokeModel 경로에서는 Claude Code와 같은 방식을 쓰고, 그 외 경로에서는 `tools` 배열에 추가합니다.

| 항목 | 이 레포 | Claude Code | Codex |
|---|---|---|---|
| 검색 실행 | 앱의 `search_tools` | `ToolSearch` tool, 결과는 `tool_reference`로 API가 확장 | `tool_search` (클라이언트 실행) |
| 로드 방식 | InvokeModel: `tool_reference`, 그 외: `bind_tools`에 추가 | `defer_loading` + 대화 중간에 정의 삽입 | 검색 결과에 `defer_loading` 정의를 담아 반환 |
| 지연 대상 | core 8개 외 전부 | MCP tool과 일부 내장 tool | MCP tool 등 (검색 지원 모델에서) |
| 활성화 조건 | 지연 tool 15개 이상 | 기본 켜짐 (`auto`는 context의 10% 기준) | 모델이 지원하면 켜짐 |
| 처음에 보이는 정보 | 서버별 tool 이름 전체 | tool 이름과 서버 instructions | 소스(서버, 앱) 이름과 설명 |
| 검색 알고리즘 | 직접 만든 키워드 점수 | 이름, 설명 매칭 (API는 regex, BM25 제공) | BM25 (영어 설정) |
| 기본 결과 수 | 8개, 서버만 지정하면 최대 25개 | 5개 | 8개 |
| compaction 이후 | InvokeModel: 검색 결과가 압축되면 다시 검색, 그 외: 계속 로드 상태 | 발견 시점이 압축되면 다시 검색 | context에 맞춰 기록을 줄일 때 검색 결과의 tool 정의를 비울 수 있음 |

검색(`search_tools`)은 앱에서 실행하므로 Claude, GPT, Kimi에 같은 코드를 씁니다. API의 지연 로드 기능은 Bedrock Claude InvokeModel 경로에서만 씁니다.

## 검토 사항

- **압축 후 안내 문구 (InvokeModel):** system prompt는 "로드한 tool은 이후 계속 사용할 수 있습니다"라고 안내하지만, 검색 결과가 요약으로 압축되면 모델은 다시 검색해야 합니다. 압축이 일어나는 긴 대화에서 모델이 스스로 다시 검색하는지는 확인하지 않았습니다.

### 검색 알고리즘 검토

직접 만든 키워드 점수(`_score`)를 BM25로 바꿀지 검토했습니다 (2026-12-29). **현재 방식을 유지합니다.**

gateway의 tool 22개(한국어 설명 10개)와 직접 만든 query 16개로 비교했습니다. 숫자는 `1위 적중 / 5위 안 적중`입니다.

| query | 현재 점수 | BM25 (단어) | BM25 (한글 2글자) |
|---|---|---|---|
| 한국어 → 한국어 설명 (7개) | 7 / 7 | 5 / 5 | 7 / 7 |
| 한국어 → 영어 설명 (3개) | 0 / 1 | 0 / 1 | 0 / 1 |
| 영어 (6개) | 6 / 6 | 4 / 6 | 4 / 6 |

- **단어 단위 BM25:** 조사와 합성어 때문에 `날씨`, `영상 스크립트 번역`을 5위 안에서 찾지 못했습니다.
- **한글 2글자 BM25:** 한국어 결과는 현재 방식과 같았습니다.
- **영어 1위 적중:** 현재 방식은 tool 이름에 가중치를 주지만, 시험한 BM25는 이름과 설명을 합쳐 계산해 낮았습니다. BM25에 이름 가중치를 준 경우는 재보지 않았습니다.
- **한국어 query와 영어 설명:** 세 방식 모두 `리전 목록`으로 `list_regions`를 찾지 못했습니다. 겹치는 글자가 없기 때문입니다.

한국어로 영어 설명을 찾아야 한다면 다음 방법을 검토합니다.

1. `search_tools` 설명에 query에 영어 키워드를 함께 넣도록 안내합니다.
2. 영어 설명뿐인 tool에 한국어 키워드를 덧붙입니다.
3. 다국어 embedding으로 검색합니다. 호출 비용과 구현이 늘어납니다.

tool이 수백 개로 늘면 흔한 단어의 비중을 낮추는 BM25를 다시 검토합니다. query 표본이 작으므로, 실제 질문을 로그에서 모아 다시 측정하면 더 정확합니다.

## 참고 자료

- [Tool search tool (Claude API)](https://platform.claude.com/docs/en/agents-and-tools/tool-use/tool-search-tool)
- [Tool use with prompt caching](https://platform.claude.com/docs/en/agents-and-tools/tool-use/tool-use-with-prompt-caching)
- [Claude Code: MCP tool search](https://code.claude.com/docs/en/mcp)
- [Agent SDK: tool search](https://code.claude.com/docs/en/agent-sdk/tool-search)
- [openai/codex 소스](https://github.com/openai/codex) (2026-12-28 커밋 `cfbdbdc`)
- [Codex PR #29486](https://github.com/openai/codex/pull/29486): MCP tool 기본 지연 (검색 요약으로만 확인)
