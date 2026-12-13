import type { AppConfig, DashboardStats, Message, StreamEvent, Task, TaskRun } from "./types";
import { uiError, uiLog } from "./debug";

/** macOS file pickers yield NFD Hangul. Uploads store and address NFC. */
function fileWithNfcName(file: File): File {
  const name = file.name.normalize("NFC");
  if (!name || name === file.name) return file;
  return new File([file], name, {
    type: file.type,
    lastModified: file.lastModified,
  });
}


export interface RagUploadResult {
  ok: boolean;
  file_name: string;
  s3_key: string;
  url?: string | null;
  message: string;
  sync?: {
    ingestion_job_id?: string;
    status?: string;
  };
}

export interface FileUploadResult {
  ok: boolean;
  file_name: string;
  s3_key: string;
  url: string;
  content_type?: string;
}

export interface LoadFileResult {
  ok: boolean;
  file_name: string;
  workspace_path: string;
  content_type?: string;
  bytes?: number;
}

export interface LlmGatewayConfig {
  url: string;
  configured: boolean;
  key_configured?: boolean;
}

export interface LlmGatewayVerifyResult {
  ok: boolean;
  message: string;
  models: string[];
  ui_models?: string[];
}

function formatHttpErrorMessage(status: number, body: string, statusText: string): string {
  const text = (body || "").trim();
  if (text) {
    try {
      const parsed = JSON.parse(text) as { detail?: string | { msg?: string }[] };
      if (typeof parsed.detail === "string" && parsed.detail) {
        return parsed.detail;
      }
    } catch {
      // HTML/gateway pages (CloudFront 504, ALB errors) are not JSON.
    }
    const lower = text.toLowerCase();
    if (lower.includes("<html") || lower.includes("<!doctype")) {
      if (status === 504 || lower.includes("504") || lower.includes("gateway timeout")) {
        return "요청 시간이 초과되었습니다. 선택한 항목 수를 줄이거나 잠시 후 다시 시도하세요.";
      }
      if (status === 502 || status === 503 || lower.includes("502") || lower.includes("503")) {
        return "서버에 일시적으로 연결할 수 없습니다. 잠시 후 다시 시도하세요.";
      }
      return `요청에 실패했습니다 (${status || "error"}). 잠시 후 다시 시도하세요.`;
    }
  }
  return text || statusText || `Request failed (${status}).`;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const method = init?.method ?? "GET";
  uiLog(`api:${method} ${path}`);
  const res = await fetch(path, {
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
    ...init,
  });
  if (!res.ok) {
    const text = await res.text();
    uiError(`api:${method} ${path} failed`, { status: res.status, body: text });
    throw new Error(formatHttpErrorMessage(res.status, text, res.statusText));
  }
  if (res.status === 204) {
    uiLog(`api:${method} ${path} -> 204`);
    return undefined as T;
  }
  const text = await res.text();
  if (!text) {
    uiLog(`api:${method} ${path} -> empty`);
    return undefined as T;
  }
  const data = JSON.parse(text) as T;
  uiLog(`api:${method} ${path} -> ok`);
  return data;
}

export interface GraphStatus {
  user_id: string;
  exists: boolean;
  path: string | null;
  status: "idle" | "queued" | "running" | "ready" | "error" | "skipped_cooldown" | "disabled" | string;
  enabled?: boolean;
  error?: string | null;
  message?: string | null;
  last_success_at?: string | null;
  cooldown_seconds?: number;
  next_eligible_at?: string | null;
}

export type GraphPattern = "pattern1" | "pattern2" | "pattern3";

export interface SessionInfo {
  user_id: string;
  name?: string | null;
  picture?: string | null;
  llm_gateway_ready?: boolean;
  knowledge_graph_enabled?: boolean;
  graph_pattern?: GraphPattern | string;
}

export interface DrawingFloorRef {
  id: string;
  title?: string | null;
}

export type DrawingRating = "pending" | "good" | "neutral" | "bad" | "review" | "confirmed" | "retest";

export interface DrawingMemo {
  id: string;
  text: string;
  created_at: string;
}

export interface DrawingSummary {
  drawing_id: string;
  folder: string;
  source_filename: string;
  created_at: string;
  updated_at?: string;
  status: string;
  size?: number | null;
  rating?: DrawingRating | string;
  task_id?: string | null;
  /** Saved memo comments for this drawing. */
  memo_count?: number;
  floors?: DrawingFloorRef[];
}

export interface DrawingFloor {
  id: string;
  title?: string | null;
  status?: string | null;
  original: boolean;
  wall: boolean;
  validated: boolean;
  label: boolean;
  /** Named rooms in floor_label_detected.json; 0 means none. */
  label_count?: number;
}

export interface UploadDrawing {
  file_name: string;
  size: number;
  created_at: string;
  status: "used" | "ready" | string;
  drawing_id: string | null;
  workspace_path: string;
}

export interface DrawingCatalog {
  drawing_id: string;
  folder: string;
  source_filename: string;
  status: string;
  rating?: DrawingRating | string;
  floors: DrawingFloor[];
}

export interface DrawingLabelFace {
  id: string;
  area_m2: number;
}

export interface DrawingLabelTag {
  x: number;
  y: number;
  text: string;
  area_m2: number;
}

export interface DrawingLabelItem {
  label: string;
  color: [number, number, number] | number[];
  area_m2: number;
  faces: DrawingLabelFace[];
  polygons_px?: number[][][];
  tags?: DrawingLabelTag[];
  source?: "detected" | "modified" | "pending" | string;
  /** True when the face also exists in floor_label_detected.json (baked into label PNG). */
  from_detected?: boolean;
}

export interface DrawingFloorLabels {
  drawing_id: string;
  floor: string;
  label_count: number;
  pending_count?: number;
  unique_face_area_m2: number;
  overlay?: { width: number; height: number } | null;
  labels: DrawingLabelItem[];
}

export interface DocumentsStatus {
  documents_dir: string;
  projects_dir?: string;
  drawings_dir?: string;
  files?: Array<{ name: string; path: string; bytes: number; mtime?: number }>;
  exists?: boolean;
  status: "idle" | "queued" | "running" | "ready" | "error" | "unchanged" | string;
  foundation_model_parser_enabled?: boolean;
  parallel_processing_enabled?: boolean;
  error?: string | null;
  message?: string | null;
  last_success_at?: string | null;
  progress?: {
    file?: string | null;
    file_i?: number | null;
    file_n?: number | null;
    page?: number | null;
    page_n?: number | null;
    pct?: number | null;
    aggregated?: boolean | null;
  } | null;
}

export interface DocumentsConfig {
  documents_dir: string;
  projects_dir?: string;
  drawings_dir?: string;
  files?: Array<{ name: string; path: string; bytes: number; mtime?: number }>;
  foundation_model_parser_enabled?: boolean;
  parallel_processing_enabled?: boolean;
}

export interface DocumentsDocument {
  filename?: string;
  original_filename?: string;
  display_name?: string;
  md_file?: string;
  md_path?: string;
  source_path?: string;
  status?: string;
  bytes?: number;
  title?: string;
  pdf_available?: boolean;
  md_available?: boolean;
  md_bytes?: number | null;
  pdf_url?: string | null;
  pdf_api_url?: string | null;
  md_url?: string | null;
  md_workspace_path?: string | null;
  md_local_artifacts?: string | null;
  md_viewer_url?: string | null;
  md_published?: boolean;
  kind?: string;
  created_at?: string;
  updated_at?: string;
  extracted_at?: string;
}

export interface DocumentsListResult {
  documents_dir?: string;
  docs_dir?: string;
  projects_dir?: string;
  drawings_dir?: string;
  documents: DocumentsDocument[];
  doc_count?: number;
  doc_list?: string;
  doc_list_updated_at?: string | null;
  sharing_url?: string | null;
}

export interface DocumentsPresignResult {
  ok?: boolean;
  file_name: string;
  original_filename?: string;
  sanitized?: boolean;
  s3_key: string;
  content_type?: string;
  upload_url: string;
  headers?: Record<string, string>;
  expires_in?: number;
  docs_dir?: string;
}

export interface DocumentsUploadResult {
  documents_dir: string;
  docs_dir?: string;
  projects_dir?: string;
  drawings_dir?: string;
  raw_dir?: string;
  saved: {
    name: string;
    original_filename?: string;
    sanitized?: boolean;
    path: string;
    bytes: number;
    overwritten?: boolean;
  };
  count: number;
  files?: Array<{ name: string; path: string; bytes: number; mtime?: number }>;
  documents?: Array<Record<string, unknown>>;
  doc_count?: number;
  s3_key?: string;
}

export const api = {
  getSession: () => request<SessionInfo | null>("/api/session"),
  setSession: (credential: string) =>
    request<SessionInfo>("/api/session", {
      method: "POST",
      body: JSON.stringify({ credential }),
    }),
  setSessionWithAccessToken: (access_token: string) =>
    request<SessionInfo>("/api/session", {
      method: "POST",
      body: JSON.stringify({ access_token }),
    }),
  setLocalSession: (user_id: string) =>
    request<SessionInfo>("/api/session", {
      method: "POST",
      body: JSON.stringify({ user_id }),
    }),
  clearSession: () => request<void>("/api/session", { method: "DELETE" }),
  patchSessionSettings: (body: {
    knowledge_graph_enabled?: boolean;
    graph_pattern?: GraphPattern | string;
  }) =>
    request<SessionInfo>("/api/session/settings", {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  getGraphStatus: () => request<GraphStatus>("/api/graph/status"),
  rebuildGraph: (force = false) =>
    request<GraphStatus>(`/api/graph/rebuild${force ? "?force=1" : ""}`, {
      method: "POST",
    }),
  getConfig: () => request<AppConfig>("/api/config"),
  getNotionStatus: () =>
    request<{
      connected: boolean;
      fresh: boolean;
      expires_at?: number | null;
      updated_at?: string | null;
    }>("/api/session/notion"),
  getOAuthMcpAuthorizeUrl: (provider: "notion", write = false) =>
    request<{ url: string; manual?: boolean }>(
      `/api/session/${provider}/authorize${write ? "?write=true" : ""}`,
    ),
  exchangeOAuthMcp: (provider: "notion", url: string) =>
    request<{ connected: boolean; fresh: boolean }>(
      `/api/session/${provider}/exchange`,
      {
        method: "POST",
        body: JSON.stringify({ url }),
      },
    ),
  disconnectOAuthMcp: (provider: "notion") =>
    request<void>(`/api/session/${provider}`, { method: "DELETE" }),
  getDocumentsStatus: () => request<DocumentsStatus>("/api/documents/status"),
  getDocumentsConfig: () => request<DocumentsConfig>("/api/documents/config"),
  putDocumentsConfig: (body: {
    foundation_model_parser_enabled?: boolean;
    parallel_processing_enabled?: boolean;
  }) =>
    request<DocumentsConfig>("/api/documents/config", {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  getDocumentsProjectList: (publishMd = true) =>
    request<DocumentsListResult>(
      `/api/documents/project-list${publishMd ? "" : "?publish_md=0"}`,
    ),
  getDocumentsDrawingList: (publishMd = true) =>
    request<DocumentsListResult>(
      `/api/documents/drawing-list${publishMd ? "" : "?publish_md=0"}`,
    ),
  deleteDocumentsDocument: (
    filename: string,
    kind: "project" | "drawing" = "project",
  ) =>
    request<{ ok: boolean }>(
      `/api/documents/documents/${encodeURIComponent(filename)}?kind=${encodeURIComponent(kind)}`,
      { method: "DELETE" },
    ),
  uploadDocumentsProjectFile: async (
    file: File,
  ): Promise<DocumentsUploadResult> => {
    uiLog("documents:project-upload start", { name: file.name, size: file.size });
    const presign = await request<DocumentsPresignResult>(
      "/api/documents/projects/presign",
      {
        method: "POST",
        body: JSON.stringify({
          file_name: file.name,
          size: file.size,
          content_type: file.type || undefined,
        }),
      },
    );
    if (!presign.upload_url || !presign.s3_key) {
      throw new Error("Presign succeeded but no upload URL was returned");
    }
    uiLog("documents:project-upload put start", {
      name: presign.file_name,
      s3_key: presign.s3_key,
      size: file.size,
    });
    let putRes: Response;
    try {
      putRes = await fetch(presign.upload_url, {
        method: "PUT",
        headers: presign.headers || { "Content-Type": file.type || "application/octet-stream" },
        body: file,
      });
    } catch (err) {
      const detail = err instanceof Error ? err.message : String(err);
      uiError("documents:project-upload put network error", { detail });
      throw new Error(`S3 upload failed: ${detail}`);
    }
    if (!putRes.ok) {
      const text = await putRes.text().catch(() => "");
      uiError("documents:project-upload put failed", {
        status: putRes.status,
        body: text,
      });
      const msgMatch = text.match(/<Message>([^<]+)<\/Message>/i);
      throw new Error(
        msgMatch?.[1] || `S3 upload failed (HTTP ${putRes.status})`,
      );
    }
    const data = await request<DocumentsUploadResult>(
      "/api/documents/projects/complete",
      {
        method: "POST",
        body: JSON.stringify({
          file_name: presign.file_name,
          s3_key: presign.s3_key,
          size: file.size,
          original_filename: file.name,
        }),
      },
    );
    uiLog("documents:project-upload ok", {
      name: data.saved?.name,
      s3_key: data.s3_key,
    });
    return data;
  },
  uploadDocumentsDrawingFile: async (
    file: File,
  ): Promise<DocumentsUploadResult> => {
    uiLog("documents:drawing-upload start", { name: file.name, size: file.size });
    const presign = await request<DocumentsPresignResult>(
      "/api/documents/drawings/presign",
      {
        method: "POST",
        body: JSON.stringify({
          file_name: file.name,
          size: file.size,
          content_type: file.type || undefined,
        }),
      },
    );
    if (!presign.upload_url || !presign.s3_key) {
      throw new Error("Presign succeeded but no upload URL was returned");
    }
    uiLog("documents:drawing-upload put start", {
      name: presign.file_name,
      s3_key: presign.s3_key,
      size: file.size,
    });
    let putRes: Response;
    try {
      putRes = await fetch(presign.upload_url, {
        method: "PUT",
        headers: presign.headers || { "Content-Type": file.type || "application/octet-stream" },
        body: file,
      });
    } catch (err) {
      const detail = err instanceof Error ? err.message : String(err);
      uiError("documents:drawing-upload put network error", { detail });
      throw new Error(`S3 upload failed: ${detail}`);
    }
    if (!putRes.ok) {
      const text = await putRes.text().catch(() => "");
      uiError("documents:drawing-upload put failed", {
        status: putRes.status,
        body: text,
      });
      const msgMatch = text.match(/<Message>([^<]+)<\/Message>/i);
      throw new Error(
        msgMatch?.[1] || `S3 upload failed (HTTP ${putRes.status})`,
      );
    }
    const data = await request<DocumentsUploadResult>(
      "/api/documents/drawings/complete",
      {
        method: "POST",
        body: JSON.stringify({
          file_name: presign.file_name,
          s3_key: presign.s3_key,
          size: file.size,
          original_filename: file.name,
        }),
      },
    );
    uiLog("documents:drawing-upload ok", {
      name: data.saved?.name,
      s3_key: data.s3_key,
    });
    return data;
  },
  syncDocuments: (full = false, model?: string) => {
    const params = new URLSearchParams();
    if (full) params.set("full", "1");
    if (model) params.set("model", model);
    const qs = params.toString();
    return request<DocumentsStatus>(`/api/documents/sync${qs ? `?${qs}` : ""}`, {
      method: "POST",
    });
  },
  getAdminDashboard: () => request<DashboardStats>("/api/admin/dashboard"),
  listDrawings: () => request<{ drawings: DrawingSummary[] }>("/api/drawings"),
  linkDrawingTask: (body: { file_name: string; task_id: string; drawing_id?: string | null }) =>
    request<{ ok: boolean; task_id: string }>("/api/drawings/task-link", {
      method: "POST",
      body: JSON.stringify({
        file_name: body.file_name,
        task_id: body.task_id,
        drawing_id: body.drawing_id || null,
      }),
    }),
  getDrawingFloors: (drawingId: string) =>
    request<DrawingCatalog>(`/api/drawings/${encodeURIComponent(drawingId)}/floors`),
  getDrawingFloorLabels: (drawingId: string, floor: string) =>
    request<DrawingFloorLabels>(
      `/api/drawings/${encodeURIComponent(drawingId)}/floors/${encodeURIComponent(floor)}/labels`,
    ),
  addDrawingFloorLabelManual: (
    drawingId: string,
    floor: string,
    body:
      | { x_px: number; y_px: number; boundary?: "wall" | "entity"; kind?: "unnamed" | "exclude" }
      | {
          x0_px: number;
          y0_px: number;
          x1_px: number;
          y1_px: number;
          kind?: "unnamed" | "exclude";
        },
  ) =>
    request<DrawingFloorLabels>(
      `/api/drawings/${encodeURIComponent(drawingId)}/floors/${encodeURIComponent(floor)}/labels/manual`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  undoDrawingFloorLabelManual: (drawingId: string, floor: string, label?: string) => {
    const query = label ? `?label=${encodeURIComponent(label)}` : "";
    return request<DrawingFloorLabels>(
      `/api/drawings/${encodeURIComponent(drawingId)}/floors/${encodeURIComponent(floor)}/labels/manual${query}`,
      { method: "DELETE" },
    );
  },
  commitDrawingFloorLabelManual: (drawingId: string, floor: string) =>
    request<DrawingFloorLabels>(
      `/api/drawings/${encodeURIComponent(drawingId)}/floors/${encodeURIComponent(floor)}/labels/manual/commit`,
      { method: "POST", body: "{}" },
    ),
  cancelDrawingFloorLabelManual: (drawingId: string, floor: string) =>
    request<DrawingFloorLabels>(
      `/api/drawings/${encodeURIComponent(drawingId)}/floors/${encodeURIComponent(floor)}/labels/manual/cancel`,
      { method: "POST", body: "{}" },
    ),
  setDrawingRating: (drawingId: string, rating: DrawingRating) =>
    request<{ ok: boolean; drawing_id: string; rating: DrawingRating }>(
      `/api/drawings/${encodeURIComponent(drawingId)}/rating`,
      { method: "PATCH", body: JSON.stringify({ rating }) },
    ),
  listDrawingMemos: (drawingId: string) =>
    request<{ drawing_id: string; folder: string; memos: DrawingMemo[] }>(
      `/api/drawings/${encodeURIComponent(drawingId)}/memos`,
    ),
  addDrawingMemo: (drawingId: string, text: string) =>
    request<{
      ok: boolean;
      drawing_id: string;
      folder: string;
      memo: DrawingMemo;
      memos: DrawingMemo[];
    }>(`/api/drawings/${encodeURIComponent(drawingId)}/memos`, {
      method: "POST",
      body: JSON.stringify({ text }),
    }),
  updateDrawingMemo: (drawingId: string, memoId: string, text: string) =>
    request<{
      ok: boolean;
      drawing_id: string;
      folder: string;
      memo: DrawingMemo;
      memos: DrawingMemo[];
    }>(
      `/api/drawings/${encodeURIComponent(drawingId)}/memos/${encodeURIComponent(memoId)}`,
      { method: "PATCH", body: JSON.stringify({ text }) },
    ),
  deleteDrawingMemo: (drawingId: string, memoId: string) =>
    request<{
      ok: boolean;
      drawing_id: string;
      folder: string;
      memos: DrawingMemo[];
    }>(
      `/api/drawings/${encodeURIComponent(drawingId)}/memos/${encodeURIComponent(memoId)}`,
      { method: "DELETE" },
    ),
  deleteDrawing: (drawingId: string) =>
    request<{ ok: boolean; drawing_id: string }>(
      `/api/drawings/${encodeURIComponent(drawingId)}`,
      { method: "DELETE" },
    ),
  listUploadDrawings: () =>
    request<{ files: UploadDrawing[] }>("/api/files/uploads"),
  deleteUploadDrawing: (fileName: string) =>
    request<{ ok: boolean; file_name: string }>(
      `/api/files/uploads?name=${encodeURIComponent(fileName)}`,
      { method: "DELETE" },
    ),
  getLlmGateway: () =>
    request<LlmGatewayConfig>("/api/config/llm-gateway"),
  verifyLlmGateway: (body: { url: string; key?: string }) =>
    request<LlmGatewayVerifyResult>("/api/config/llm-gateway/verify", {
      method: "POST",
      body: JSON.stringify({ url: body.url, key: body.key ?? "" }),
    }),
  listTasks: () => request<{ tasks: Task[] }>("/api/tasks"),
  createTask: (body: Partial<Task>) =>
    request<Task>("/api/tasks", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  getTask: (id: string) => request<Task>(`/api/tasks/${id}`),
  patchTask: (id: string, body: Partial<Task>) =>
    request<Task>(`/api/tasks/${id}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  deleteTask: (id: string) =>
    request<{ ok: boolean }>(`/api/tasks/${id}`, { method: "DELETE" }),
  getMessages: (id: string) =>
    request<{ messages: Message[] }>(`/api/tasks/${id}/messages`),
  getTaskRun: (id: string) => request<TaskRun>(`/api/tasks/${id}/run`),
  cancelTaskRun: (id: string) =>
    request<{ ok: boolean; task_id: string; cancelled: boolean }>(
      `/api/tasks/${id}/cancel`,
      { method: "POST" },
    ),
  addMessage: (
    id: string,
    body: {
      role?: "assistant" | "user";
      content: string;
      images?: string[];
      tool_events?: Message["tool_events"];
    },
  ) =>
    request<Message>(`/api/tasks/${id}/messages`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  uploadToRag: async (file: File): Promise<RagUploadResult> => {
    uiLog("rag:upload start", { name: file.name, size: file.size });
    const form = new FormData();
    form.append("file", file);
    const res = await fetch("/api/rag/upload", {
      method: "POST",
      credentials: "include",
      body: form,
    });
    if (!res.ok) {
      const text = await res.text();
      uiError("rag:upload failed", { status: res.status, body: text });
      let message = text || res.statusText;
      try {
        const parsed = JSON.parse(text) as { detail?: string };
        if (typeof parsed.detail === "string" && parsed.detail) {
          message = parsed.detail;
        }
      } catch {
        // keep raw text
      }
      throw new Error(message);
    }
    const data = (await res.json()) as RagUploadResult;
    uiLog("rag:upload complete", data);
    return data;
  },
  uploadFile: async (file: File): Promise<FileUploadResult> => {
    uiLog("file:upload start", { name: file.name, size: file.size, type: file.type });
    const form = new FormData();
    form.append("file", file);
    const res = await fetch("/api/files/upload", {
      method: "POST",
      credentials: "include",
      body: form,
    });
    if (!res.ok) {
      const text = await res.text();
      uiError("file:upload failed", { status: res.status, body: text });
      throw new Error(text || res.statusText);
    }
    const data = (await res.json()) as FileUploadResult;
    if (!data.url) {
      throw new Error("Upload succeeded but no URL was returned");
    }
    uiLog("file:upload complete", data);
    return data;
  },
  loadFile: async (file: File): Promise<LoadFileResult> => {
    file = fileWithNfcName(file);
    uiLog("file:load start", { name: file.name, size: file.size, type: file.type });
    const form = new FormData();
    form.append("file", file);
    const res = await fetch("/api/files/load", {
      method: "POST",
      credentials: "include",
      body: form,
    });
    if (!res.ok) {
      const text = await res.text();
      uiError("file:load failed", { status: res.status, body: text });
      let message = text || res.statusText;
      try {
        const parsed = JSON.parse(text) as { detail?: string };
        if (typeof parsed.detail === "string" && parsed.detail) {
          message = parsed.detail;
        }
      } catch {
        // keep raw text
      }
      throw new Error(message);
    }
    const data = (await res.json()) as LoadFileResult;
    if (!data.workspace_path) {
      throw new Error("Load succeeded but no workspace path was returned");
    }
    uiLog("file:load complete", data);
    return data;
  },
  streamChat: async function* (
    taskId: string,
    prompt: string,
    files: string[] = [],
    signal?: AbortSignal,
  ): AsyncGenerator<StreamEvent> {
    uiLog("chat:stream start", { taskId, prompt, files });
    const res = await fetch(`/api/tasks/${taskId}/chat`, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ prompt, files }),
      signal,
    });
    if (!res.ok || !res.body) {
      const body = await res.text();
      uiError("chat:stream request failed", { status: res.status, body });
      throw new Error("Chat request failed. Please try again.");
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let eventCount = 0;

    try {
      while (true) {
        if (signal?.aborted) {
          throw new DOMException("Aborted", "AbortError");
        }
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const parts = buffer.split("\n\n");
        buffer = parts.pop() ?? "";
        for (const part of parts) {
          const line = part
            .split("\n")
            .find((l) => l.startsWith("data:"));
          if (!line) continue;
          const payload = line.slice(5).trim();
          if (!payload) continue;
          const event = JSON.parse(payload) as StreamEvent;
          eventCount += 1;
          if (event.type === "token") {
            const text = event.data ?? "";
            uiLog("chat:sse token", { chars: text.length, preview: text.slice(0, 80) });
          } else if (event.type === "error") {
            uiError("chat:sse error", event);
          } else {
            uiLog(`chat:sse ${event.type}`, event);
          }
          yield event;
        }
      }
    } catch (err) {
      try {
        await reader.cancel();
      } catch {
        /* ignore cancel errors */
      }
      throw err;
    }

    uiLog("chat:stream end", { taskId, eventCount });
  },
};
