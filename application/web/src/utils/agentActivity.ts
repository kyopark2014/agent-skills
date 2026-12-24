import type { ToolEvent } from "../types";

export interface AgentActivityStep {
  id: string;
  label: string;
  detail?: string;
  pending: boolean;
}

export interface AgentActivityState {
  summary: string;
  steps: AgentActivityStep[];
}

const TOOL_PROGRESS: Record<string, string> = {
  vault_tree: "노트 목록 확인 중",
  vault_list: "노트 목록 확인 중",
  vault_read: "문서 구조 검토 중",
  vault_search: "노트 검색 중",
  vault_graph: "그래프 관계 확인 중",
  vault_backlinks: "백링크 확인 중",
  vault_write: "노트 저장 중",
  vault_append: "노트에 내용 추가 중",
  vault_delete: "노트 삭제 중",
  vault_mkdir: "폴더 생성 중",
  vault_move: "노트 이동 중",
  vault_rename: "노트 이름 변경 중",
  get_skill_instructions: "작업 지침 확인 중",
  read_file: "파일 읽는 중",
  write_file: "파일 작성 중",
  grep: "파일 검색 중",
  execute_code: "코드 실행 중",
  bash: "명령 실행 중",
  upload_file_to_s3: "파일 업로드 중",
  get_current_time: "시간 확인 중",
  tavily_search: "웹 검색 중",
  web_search: "웹 검색 중",
  web_fetch: "웹 페이지 읽는 중",
  get_markdown: "웹 페이지 읽는 중",
  get_markdown_summary: "웹 페이지 읽는 중",
  get_raw_text: "웹 페이지 읽는 중",
  get_rendered_html: "웹 페이지 읽는 중",
  tavily_web_search: "웹 검색 중",
  websearch: "웹 검색 중",
  search_tools: "도구 불러오는 중",
  view_image: "이미지 확인 중",
  recall_memory: "기억 확인 중",
  recall_wiki: "위키 검색 중",
  wiki_search: "위키 검색 중",
};

/**
 * MCP tools arrive as `{server}___{tool}` (e.g. `tavily-search___tavily_web_search`).
 * Keep only the tool part for lookups and display.
 */
export function bareToolName(tool: string | undefined): string {
  const name = (tool ?? "").trim();
  const at = name.lastIndexOf("___");
  return at >= 0 ? name.slice(at + 3) : name;
}

/** Server part of a `{server}___{tool}` name, if any. */
export type ToolIconKind =
  | "web"
  | "search"
  | "file-read"
  | "file-write"
  | "terminal"
  | "code"
  | "upload"
  | "note"
  | "memory"
  | "clock"
  | "image"
  | "load"
  | "generic";

const TOOL_ICON: Record<string, ToolIconKind> = {
  web_fetch: "web",
  get_markdown: "web",
  get_markdown_summary: "web",
  get_raw_text: "web",
  get_rendered_html: "web",
  tavily_search: "search",
  tavily_web_search: "search",
  web_search: "search",
  websearch: "search",
  grep: "search",
  wiki_search: "search",
  recall_wiki: "search",
  vault_search: "search",
  read_file: "file-read",
  get_skill_instructions: "file-read",
  write_file: "file-write",
  bash: "terminal",
  execute_code: "code",
  upload_file_to_s3: "upload",
  vault_upload: "upload",
  recall_memory: "memory",
  get_current_time: "clock",
  view_image: "image",
  search_tools: "load",
};

/** Icon category for a tool call (falls back to the wrench). */
export function toolIconKind(tool: string | undefined): ToolIconKind {
  const name = bareToolName(tool);
  if (TOOL_ICON[name]) return TOOL_ICON[name];
  if (name.startsWith("vault_")) return "note";
  return "generic";
}

export function serverFromToolName(tool: string | undefined): string | undefined {
  const name = (tool ?? "").trim();
  const at = name.lastIndexOf("___");
  return at > 0 ? name.slice(0, at) : undefined;
}

/** "…하는 중" progress label → completed label ("파일 읽는 중" → "파일 읽기 완료"). */
export function toDoneLabel(label: string, failed = false): string {
  if (failed) {
    return label
      .replace(/불러오는 중$/, "불러오기 실패")
      .replace(/읽는 중$/, "읽기 실패")
      .replace(/ 중$/, " 실패");
  }
  return label
    .replace(/불러오는 중$/, "불러오기 완료")
    .replace(/읽는 중$/, "읽기 완료")
    .replace(/ 중$/, " 완료");
}

function inputRecord(input: unknown): Record<string, unknown> | null {
  if (!input || typeof input !== "object" || Array.isArray(input)) return null;
  return input as Record<string, unknown>;
}

function stringField(
  input: Record<string, unknown> | null,
  ...keys: string[]
): string | undefined {
  if (!input) return undefined;
  for (const key of keys) {
    const value = input[key];
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  return undefined;
}

function skillNameFromEvent(event: ToolEvent): string | undefined {
  if (event.skillName) return event.skillName;
  if (event.tool !== "get_skill_instructions") return undefined;
  return stringField(inputRecord(event.input), "skill_name", "skillName");
}

function pathFromEvent(event: ToolEvent): string | undefined {
  return stringField(
    inputRecord(event.input),
    "path",
    "filepath",
    "file_path",
    "filePath",
    "note_path",
    "notePath",
  );
}

export function progressForTool(event: ToolEvent): string {
  const raw = event.tool?.trim();
  if (!raw) return "도구 실행 중";
  const tool = bareToolName(raw);

  if (tool === "get_skill_instructions") {
    const skill = skillNameFromEvent(event);
    return skill ? `${skill} 지침 확인 중` : TOOL_PROGRESS[tool];
  }

  const mapped = TOOL_PROGRESS[tool];
  if (mapped) return mapped;

  if (event.mcpServer === "use-vault" || tool.startsWith("vault_")) {
    return `vault 작업 중 (${tool})`;
  }
  return `${tool} 실행 중`;
}

/** Shorten a URL to `host/path…` so rows stay on one line. */
export function shortUrl(url: string, max = 56): string {
  let text = url.trim();
  try {
    const u = new URL(text);
    text = `${u.host}${u.pathname === "/" ? "" : u.pathname}${u.search}`;
  } catch {
    text = text.replace(/^https?:\/\//, "");
  }
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

function firstLine(text: string, max = 80): string {
  const line = text.trim().split("\n")[0] ?? "";
  return line.length > max ? `${line.slice(0, max - 1)}…` : line;
}

/**
 * The one thing a row is "about": a search query, URL, command, path or skill.
 * Shown bold next to the action label, so rows of the same tool stay
 * distinguishable ("웹 페이지 읽기" ×3).
 */
export function targetForEvent(event: ToolEvent): string | undefined {
  const tool = bareToolName(event.tool);
  const input = inputRecord(event.input);

  if (tool === "search_tools") {
    return (
      stringField(input, "server") ??
      stringField(input, "query")
    );
  }
  const url = stringField(input, "url", "uri");
  if (url) return shortUrl(url);

  const query = stringField(input, "query", "q", "search_query", "keyword");
  if (query) return `“${firstLine(query, 60)}”`;

  if (tool === "bash" || tool === "execute_code") {
    const code = stringField(input, "command", "code");
    if (code) return firstLine(code);
  }

  const path = pathFromEvent(event) ?? stringField(input, "filepath");
  if (path) return path;

  const skill = skillNameFromEvent(event);
  if (skill) return skill;

  // Common "what is this call about" keys (weather, places, symbols, ...).
  const subject = stringField(
    input,
    "location",
    "region",
    "city",
    "place",
    "area",
    "address",
    "symbol",
    "ticker",
    "name",
    "title",
    "topic",
    "id",
  );
  if (subject) return firstLine(subject, 60);

  // Unknown tool: show its first short string argument so the row is not blank.
  if (input) {
    for (const value of Object.values(input)) {
      if (typeof value === "string" && value.trim() && value.length <= 60) {
        return firstLine(value, 60);
      }
    }
  }

  if (event.type === "info" && event.data?.trim()) return firstLine(event.data);
  return undefined;
}

/** Kept for the live activity strip; same as the row target. */
export function detailForEvent(event: ToolEvent): string | undefined {
  return targetForEvent(event);
}

/**
 * Count lines of a tool result payload (what Claude Code shows as "N lines").
 * Returns undefined for an empty result so no "0줄" is shown. Python-style
 * reprs carry literal "\\n" escapes, which are counted as line breaks too.
 */
export function countResultLines(data: string | undefined): number | undefined {
  if (!data) return undefined;
  const trimmed = data.replace(/\\n/g, "\n").replace(/\s+$/, "");
  if (!trimmed) return undefined;
  return trimmed.split("\n").length;
}

/**
 * True when a tool result is an error. Only the start of the text is checked, so a
 * successful output that merely mentions "Error" later on is not flagged.
 * Covers "Error: ..." from our tools, "Error executing code", "STDERR"-less
 * failures such as timeouts, and MCP results flagged `isError`.
 */
export function isToolResultError(event: ToolEvent | undefined): boolean {
  if (!event) return false;
  const head = (event.data ?? "").trimStart().slice(0, 200);
  if (/^(Error\b|Error executing|\{\s*"error"\s*:)/i.test(head)) return true;
  const app = event.mcpApp?.toolResult;
  return app?.isError === true;
}

/** `850ms` / `1.2s` / `1분 05초`. */
export function formatDuration(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return "";
  if (ms < 1000) return `${Math.max(1, Math.round(ms))}ms`;
  const sec = ms / 1000;
  if (sec < 60) return `${sec < 10 ? sec.toFixed(1) : Math.round(sec)}s`;
  const m = Math.floor(sec / 60);
  const s = Math.round(sec % 60);
  return `${m}분 ${String(s).padStart(2, "0")}초`;
}

function eventKey(event: ToolEvent, index: number): string {
  return event.toolUseId || `${event.type}-${event.tool ?? "x"}-${index}`;
}

/** Build a Claude-like activity summary from live stream tool events. */
export function deriveAgentActivity(
  events: ToolEvent[],
  streamText = "",
): AgentActivityState | null {
  const steps: AgentActivityStep[] = [];
  const byId = new Map<string, number>();

  events.forEach((event, index) => {
    if (event.type === "text") return;

    if (event.type === "info") {
      const detail = detailForEvent(event);
      if (!detail) return;
      steps.push({
        id: eventKey(event, index),
        label: detail,
        pending: false,
      });
      return;
    }

    if (event.type === "tool") {
      const id = event.toolUseId || eventKey(event, index);
      const step: AgentActivityStep = {
        id,
        label: progressForTool(event),
        detail: detailForEvent(event),
        pending: true,
      };
      const existing = byId.get(id);
      if (existing !== undefined) {
        steps[existing] = step;
      } else {
        byId.set(id, steps.length);
        steps.push(step);
      }
      return;
    }

    if (event.type === "tool_result") {
      const id = event.toolUseId || eventKey(event, index);
      const existing = byId.get(id);
      const label = toDoneLabel(progressForTool(event));
      const step: AgentActivityStep = {
        id,
        label,
        detail: detailForEvent(event),
        pending: false,
      };
      if (existing !== undefined) {
        steps[existing] = {
          ...steps[existing],
          label: step.label,
          detail: step.detail ?? steps[existing].detail,
          pending: false,
        };
      } else {
        byId.set(id, steps.length);
        steps.push(step);
      }
    }
  });

  const pending = [...steps].reverse().find((s) => s.pending);
  const latest = steps[steps.length - 1];
  const hasLiveText = Boolean(streamText.trim());

  let summary: string;
  if (pending) {
    summary = pending.label;
  } else if (hasLiveText) {
    summary = "응답 작성 중";
  } else if (latest) {
    summary = "다음 단계 준비 중";
  } else {
    summary = "요청 처리 중";
  }

  return { summary, steps };
}
