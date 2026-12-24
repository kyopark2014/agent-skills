export interface Task {
  id: string;
  user_id: string;
  title: string;
  runtime_session_id: string;
  model_name: string;
  skills: string[];
  mcp_servers: string[];
  guardrail_enabled: boolean;
  llm_gateway_enabled: boolean;
  memory_enabled: boolean;
  pinned: boolean;
  created_at: string;
  updated_at: string;
  /** Present on search hits when a message matched the query. */
  snippet?: string | null;
}

export interface McpAppPayload {
  resourceUri: string;
  /** Inline HTML when present; otherwise the host fetches via resourceUri. */
  html?: string;
  tool: string;
  mcpServer?: string;
  mimeType?: string;
  csp?: Record<string, unknown>;
  prefersBorder?: boolean;
  /** Arguments the model passed to the tool (delivered as ui/notifications/tool-input). */
  toolInput?: Record<string, unknown>;
  toolResult?: {
    content: Array<{ type: string; text?: string; [key: string]: unknown }>;
    structuredContent?: unknown;
    isError?: boolean;
  };
}

export interface ToolEvent {
  type: "text" | "tool" | "tool_result" | "info" | "context";
  tool?: string;
  /** MCP server name when the tool belongs to a selected MCP server. */
  mcpServer?: string;
  /** Skill name when the tool is get_skill_instructions. */
  skillName?: string;
  input?: unknown;
  toolUseId?: string;
  data?: string;
  /** MCP Apps UI payload (html + initial tool result). */
  mcpApp?: McpAppPayload;
  /**
   * Client-side receive time (ms since epoch), set while streaming only.
   * Used to show how long a tool call took; not persisted, so it is absent
   * on messages reloaded from the server.
   */
  receivedAt?: number;
}

export interface Message {
  id: string;
  task_id: string;
  role: "user" | "assistant";
  content: string;
  images: string[];
  tool_events: ToolEvent[];
  /** `streaming` is a partial assistant row overwritten when the turn finishes. */
  status?: "streaming" | "complete";
  created_at: string;
}

export interface AppConfig {
  projectName: string;
  google_client_id?: string;
  /** Cognito Hosted UI (Google federation) login is available. */
  cognito_login?: boolean;
  local_auth_bypass?: boolean;
  is_admin?: boolean;
  skills: string[];
  mcp_servers: string[];
  models: string[];
  gateway_models?: string[];
  default_model: string;
  default_gateway_model?: string;
  default_skills: string[];
  default_mcp_servers: string[];
  /** Per-user Settings defaults (shared across all tasks). */
  default_guardrail_enabled?: boolean;
  default_memory_enabled?: boolean;
  default_llm_gateway_enabled?: boolean;
  llm_gateway_configured?: boolean;
  notion_connected?: boolean;
  notion_fresh?: boolean;
}

export interface DashboardSummary {
  total_users: number;
  google_users: number;
  legacy_users: number;
  total_tasks: number;
  total_messages: number;
  total_logins: number;
  logins_today: number;
  active_users_today: number;
  logins_7d: number;
  active_users_7d: number;
}

export interface DashboardUser {
  user_id: string;
  task_count: number;
  message_count: number;
  login_count: number;
  first_seen?: string | null;
  last_active?: string | null;
  last_login?: string | null;
  auth_methods: string[];
  is_google: boolean;
}

export interface DashboardLogin {
  id: string;
  user_id: string;
  method: string;
  name?: string | null;
  picture?: string | null;
  logged_at: string;
}

export interface DashboardDailyLogin {
  date: string;
  logins: number;
  unique_users: number;
}

export interface DashboardStats {
  summary: DashboardSummary;
  users: DashboardUser[];
  recent_logins: DashboardLogin[];
  daily_logins: DashboardDailyLogin[];
}

export interface ContextBreakdown {
  /** Estimated input tokens (bytes/4) for this model request. */
  total: number;
  parts: Record<string, number>;
  top_tool_results: [string, number][];
  top_tool_defs: [string, number][];
  tool_count: number;
  reported_input?: number | null;
  cache_read?: number;
  cache_creation?: number;
  context_window?: number;
}

export interface StreamEvent {
  type: "token" | "text" | "tool" | "tool_result" | "info" | "context" | "done" | "error";
  data?: string;
  context?: ContextBreakdown;
  content?: string;
  images?: string[];
  tool_events?: ToolEvent[];
  tool?: string;
  input?: unknown;
  toolUseId?: string;
  mcpServer?: string;
  skillName?: string;
  mcpApp?: McpAppPayload;
}

export type TaskRunStatus =
  | "idle"
  | "running"
  | "pending"
  | "done"
  | "error"
  | "missing";

export interface TaskRun {
  task_id: string;
  status: TaskRunStatus;
  content: string;
  images: string[];
  error?: string | null;
  source?: "messages" | "registry" | "checkpoint" | null;
  hydrated: boolean;
  tool_events?: ToolEvent[];
}
