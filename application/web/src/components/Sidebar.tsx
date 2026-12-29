import { useEffect, useLayoutEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { api } from "../api";
import { formatBrandTitle } from "../formatBrandTitle";
import { BrandTitle } from "./BrandTitle";
import { useTheme } from "../hooks/useTheme";
import { connectMcpOAuth } from "../mcpOAuth";
import type { Theme } from "../theme";
import type { AppConfig, Task } from "../types";
import { ConfigDrawer } from "./ConfigDrawer";
import { DocumentsListModal } from "./DocumentsListModal";
import { KnowledgeGraphModal } from "./KnowledgeGraphModal";
import { LlmGatewayModal } from "./LlmGatewayModal";
import { OAuthMcpFooter } from "./OAuthMcpFooter";
import { SyncProgressModal } from "./SyncProgressModal";
import { TaskListItem } from "./TaskListItem";
import {
  AppearanceIcon,
  ChevronIcon,
  DashboardIcon,
  DocumentsIcon,
  GuardrailIcon,
  KnowledgeGraphIcon,
  LlmGatewayIcon,
  LogoutIcon,
  McpIcon,
  MemoryIcon,
  ModelIcon,
  NewTaskIcon,
  SearchIcon,
  SettingsIcon,
  SidebarToggleIcon,
  SkillIcon,
  CloseIcon,
} from "./SidebarIcons";

type DrawerKind =
  | "skill"
  | "mcp"
  | "model"
  | "appearance"
  | "knowledge"
  | null;

const THEME_OPTIONS = ["Light", "Dark"] as const;
const KNOWLEDGE_ACTIONS = ["Sync", "Rebuild", "Graph"] as const;

function themeToLabel(theme: Theme): string {
  return theme === "light" ? "Light" : "Dark";
}

function labelToTheme(label: string): Theme {
  return label === "Light" ? "light" : "dark";
}

interface Props {
  userId: string;
  tasks: Task[];
  activeTask: Task | null;
  config: AppConfig | null;
  drawer: DrawerKind;
  open: boolean;
  onClose: () => void;
  onNewTask: () => void;
  onSelectTask: (id: string) => void;
  onOpenDrawer: (kind: DrawerKind) => void;
  onCloseDrawer: () => void;
  onPatchTask: (taskId: string, patch: Partial<Task>) => void | Promise<void>;
  onDeleteTask: (taskId: string) => void;
  onLogout: () => void;
  knowledgeGraphEnabled?: boolean;
  onPatchKnowledgeGraphEnabled?: (enabled: boolean) => void | Promise<void>;
  onOpenDashboard?: () => void;
  onRefreshConfig?: () => Promise<AppConfig | void> | AppConfig | void;
  sidebarResizing?: boolean;
  onSidebarResizeStart?: (e: ReactPointerEvent<HTMLDivElement>) => void;
  onSidebarResizeReset?: () => void;
  onCollapse?: () => void;
}

export function Sidebar({
  userId,
  tasks,
  activeTask,
  config,
  drawer,
  open,
  onClose,
  onNewTask,
  onSelectTask,
  onOpenDrawer,
  onCloseDrawer,
  onPatchTask,
  onDeleteTask,
  onLogout,
  knowledgeGraphEnabled = true,
  onPatchKnowledgeGraphEnabled,
  onOpenDashboard,
  onRefreshConfig,
  sidebarResizing = false,
  onSidebarResizeStart,
  onSidebarResizeReset,
  onCollapse,
}: Props) {
  const skillBtnRef = useRef<HTMLButtonElement>(null);
  const mcpBtnRef = useRef<HTMLButtonElement>(null);
  const modelBtnRef = useRef<HTMLButtonElement>(null);
  const appearanceBtnRef = useRef<HTMLButtonElement>(null);
  const knowledgeBtnRef = useRef<HTMLButtonElement>(null);
  const settingsSectionRef = useRef<HTMLDivElement>(null);
  const brandMenuRef = useRef<HTMLDivElement>(null);
  const searchInputRef = useRef<HTMLInputElement>(null);
  const searchRequestRef = useRef(0);
  const [llmGatewayOpen, setLlmGatewayOpen] = useState(false);
  const [knowledgeGraphOpen, setKnowledgeGraphOpen] = useState(false);
  const [settingsExpanded, setSettingsExpanded] = useState(false);
  const [settingsMenuMaxHeight, setSettingsMenuMaxHeight] = useState<number | undefined>();
  const [documentsOpen, setDocumentsOpen] = useState(false);
  const [notionBusy, setNotionBusy] = useState(false);
  const [notionError, setNotionError] = useState<string | null>(null);
  const [knowledgeSyncBusy, setKnowledgeSyncBusy] = useState(false);
  const [knowledgeSyncMessage, setKnowledgeSyncMessage] = useState<string | null>(null);
  const [knowledgeSyncPopupOpen, setKnowledgeSyncPopupOpen] = useState(false);
  const [knowledgeSyncTitle, setKnowledgeSyncTitle] = useState("Conversation Map Sync");
  const [brandMenuOpen, setBrandMenuOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [searchResults, setSearchResults] = useState<Task[] | null>(null);
  const [searchBusy, setSearchBusy] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);
  const { theme, setTheme } = useTheme();
  const skills = activeTask?.skills ?? config?.default_skills ?? [];
  const mcpServers = activeTask?.mcp_servers ?? config?.default_mcp_servers ?? [];
  const modelName = activeTask?.model_name ?? config?.default_model ?? "";
  const projectTitle = formatBrandTitle(config?.projectName ?? "agent");
  const brandTitle = formatBrandTitle(config?.projectName ?? "agent", userId);
  const trimmedSearchQuery = searchQuery.trim();
  const searchActive = searchOpen && trimmedSearchQuery.length > 0;
  const visibleTasks = searchActive ? (searchResults ?? []) : tasks;
  const pinnedTasks = visibleTasks.filter((task) => task.pinned);
  const regularTasks = visibleTasks.filter((task) => !task.pinned);
  const llmGatewayEnabled = activeTask?.llm_gateway_enabled ?? false;
  const gatewayModels = config?.gateway_models ?? [];
  const modelOptions =
    llmGatewayEnabled && gatewayModels.length > 0 ? gatewayModels : (config?.models ?? []);

  function collapseSettings() {
    setSettingsExpanded(false);
    setLlmGatewayOpen(false);
    setBrandMenuOpen(false);
    onCloseDrawer();
  }

  function openKnowledgeGraph() {
    if (!knowledgeGraphEnabled) return;
    collapseSettings();
    setKnowledgeGraphOpen(true);
  }

  useEffect(() => {
    if (!activeTask || !llmGatewayEnabled || gatewayModels.length === 0) return;
    if (gatewayModels.includes(modelName)) return;
    const next =
      config?.default_gateway_model && gatewayModels.includes(config.default_gateway_model)
        ? config.default_gateway_model
        : gatewayModels[0];
    onPatchTask(activeTask.id, { model_name: next });
  }, [
    activeTask,
    llmGatewayEnabled,
    gatewayModels,
    modelName,
    config?.default_gateway_model,
    onPatchTask,
  ]);


  useLayoutEffect(() => {
    if (!settingsExpanded) {
      setSettingsMenuMaxHeight(undefined);
      return;
    }

    function updateSettingsMenuMaxHeight() {
      const section = settingsSectionRef.current;
      if (!section) return;
      const top = section.getBoundingClientRect().top;
      setSettingsMenuMaxHeight(Math.max(160, Math.floor(top - 16)));
    }

    updateSettingsMenuMaxHeight();
    window.addEventListener("resize", updateSettingsMenuMaxHeight);
    return () => window.removeEventListener("resize", updateSettingsMenuMaxHeight);
  }, [settingsExpanded]);

  useEffect(() => {
    if (!settingsExpanded) return;

    function onPointerDown(e: MouseEvent) {
      const target = e.target;
      if (!(target instanceof Element)) return;
      if (settingsSectionRef.current?.contains(target)) return;
      if (target.closest(".config-popover")) return;
      if (
        target.closest(
          ".modal-overlay, .llm-gateway-modal, .knowledge-graph-modal, .documents-configure-modal, .documents-doc-list-modal, .documents-configure-overlay, .sync-progress-modal",
        )
      ) {
        return;
      }
      collapseSettings();
    }

    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") collapseSettings();
    }

    document.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [settingsExpanded, onCloseDrawer]);

  function closeSearch() {
    searchRequestRef.current += 1;
    setSearchOpen(false);
    setSearchQuery("");
    setSearchResults(null);
    setSearchBusy(false);
    setSearchError(null);
  }

  function toggleSearch() {
    if (searchOpen) {
      closeSearch();
      return;
    }
    collapseSettings();
    setSearchOpen(true);
  }

  function toggleBrandMenu() {
    if (brandMenuOpen) {
      setBrandMenuOpen(false);
      return;
    }
    collapseSettings();
    closeSearch();
    setBrandMenuOpen(true);
  }

  useEffect(() => {
    if (!brandMenuOpen) return;

    function onPointerDown(e: MouseEvent) {
      const target = e.target;
      if (!(target instanceof Element)) return;
      if (brandMenuRef.current?.contains(target)) return;
      setBrandMenuOpen(false);
    }

    function onKeyDown(e: KeyboardEvent) {
      if (e.key !== "Escape") return;
      e.preventDefault();
      e.stopPropagation();
      setBrandMenuOpen(false);
    }

    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown, true);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown, true);
    };
  }, [brandMenuOpen]);

  useEffect(() => {
    if (!searchOpen) return;
    searchInputRef.current?.focus();
  }, [searchOpen]);

  useEffect(() => {
    if (!searchOpen) return;
    function onKeyDown(e: KeyboardEvent) {
      if (e.key !== "Escape") return;
      e.preventDefault();
      e.stopPropagation();
      closeSearch();
    }
    document.addEventListener("keydown", onKeyDown, true);
    return () => document.removeEventListener("keydown", onKeyDown, true);
  }, [searchOpen]);

  useEffect(() => {
    if (!searchActive) {
      setSearchResults(null);
      setSearchBusy(false);
      setSearchError(null);
      return;
    }
    const localMatches = tasks.filter((task) =>
      (task.title || "").toLocaleLowerCase().includes(trimmedSearchQuery.toLocaleLowerCase()),
    );
    setSearchResults(localMatches);
    setSearchBusy(true);
    setSearchError(null);
    const requestId = ++searchRequestRef.current;
    const timer = window.setTimeout(() => {
      void api
        .searchTasks(trimmedSearchQuery)
        .then((data) => {
          if (searchRequestRef.current !== requestId) return;
          setSearchResults(data.tasks ?? []);
        })
        .catch((err) => {
          if (searchRequestRef.current !== requestId) return;
          setSearchError(err instanceof Error ? err.message : "검색에 실패했습니다.");
        })
        .finally(() => {
          if (searchRequestRef.current !== requestId) return;
          setSearchBusy(false);
        });
    }, 220);
    return () => window.clearTimeout(timer);
  }, [searchActive, trimmedSearchQuery, tasks]);

  function renderTask(task: Task, hidePinBadge = false) {
    return (
      <TaskListItem
        key={task.id}
        task={task}
        active={activeTask?.id === task.id}
        hidePinBadge={hidePinBadge}
        snippet={searchActive ? task.snippet : null}
        onSelect={() => {
          collapseSettings();
          closeSearch();
          onSelectTask(task.id);
        }}
        onDelete={() => onDeleteTask(task.id)}
        onRename={(title) => onPatchTask(task.id, { title })}
        onTogglePin={() => onPatchTask(task.id, { pinned: !task.pinned })}
      />
    );
  }

  function toggleDrawer(kind: Exclude<DrawerKind, null>) {
    onOpenDrawer(drawer === kind ? null : kind);
  }

  function handleSettingApplied() {
    collapseSettings();
  }

  function handleDrawerClose() {
    onCloseDrawer();
  }

  async function handleKnowledgeAction(choice: string) {
    if (choice === "On" || choice === "Off") {
      // Label shows current state; click toggles the opposite.
      const enabled = choice === "Off";
      try {
        await onPatchKnowledgeGraphEnabled?.(enabled);
      } finally {
        handleSettingApplied();
      }
      return;
    }
    if (choice === "Graph") {
      setKnowledgeGraphOpen(true);
      handleSettingApplied();
      return;
    }
    if (choice !== "Sync" && choice !== "Rebuild") return;
    const force = choice === "Rebuild";
    const label = force ? "Rebuild" : "동기화";
    setKnowledgeSyncTitle(force ? "Conversation Map Rebuild" : "Conversation Map Sync");
    setKnowledgeSyncPopupOpen(true);
    setKnowledgeSyncBusy(true);
    setKnowledgeSyncMessage(
      force
        ? "Conversation Map 전체 재빌드를 시작합니다…"
        : "Conversation Map 동기화를 시작합니다…",
    );
    try {
      const result = await api.rebuildGraph(force);
      const status = result.status;
      if (status === "error") {
        setKnowledgeSyncBusy(false);
        setKnowledgeSyncMessage(
          result.error || `Conversation Map ${label}에 실패했습니다.`,
        );
      } else if (status === "skipped_cooldown") {
        setKnowledgeSyncBusy(false);
        setKnowledgeSyncMessage(
          force
            ? "이미 재빌드가 진행 중이거나 잠시 대기 중입니다."
            : "잠시 후 다시 동기화할 수 있습니다.",
        );
      } else if (status === "disabled") {
        setKnowledgeSyncBusy(false);
        setKnowledgeSyncMessage(
          "Conversation Map이 Off 상태입니다. On으로 켠 뒤 다시 시도하세요.",
        );
      } else if (status === "queued" || status === "running") {
        setKnowledgeSyncBusy(true);
        setKnowledgeSyncMessage(
          result.message ||
            (force
              ? "Conversation Map 전체 재빌드를 백그라운드에서 실행 중입니다."
              : "Conversation Map 동기화를 백그라운드에서 실행 중입니다."),
        );
      } else {
        setKnowledgeSyncBusy(false);
        setKnowledgeSyncMessage(
          force
            ? "Conversation Map 재빌드가 완료되었습니다."
            : "Conversation Map 동기화가 완료되었습니다.",
        );
      }
    } catch (err) {
      setKnowledgeSyncBusy(false);
      setKnowledgeSyncMessage(
        err instanceof Error ? err.message : `Conversation Map ${label}에 실패했습니다.`,
      );
    } finally {
      handleSettingApplied();
    }
  }

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;

    async function pollKnowledgeSync() {
      try {
        const next = await api.getGraphStatus();
        if (cancelled) return;
        const busy = next.status === "queued" || next.status === "running";
        setKnowledgeSyncBusy(busy);
        if (busy) {
          setKnowledgeSyncMessage(
            next.message || "Conversation Map 동기화를 백그라운드에서 실행 중입니다.",
          );
          timer = setTimeout(pollKnowledgeSync, 2500);
          return;
        }
        if (next.status === "ready") {
          setKnowledgeSyncMessage("Conversation Map 동기화가 완료되었습니다.");
        } else if (next.status === "error") {
          setKnowledgeSyncMessage(next.error || "Conversation Map 동기화에 실패했습니다.");
        }
      } catch {
        if (cancelled) return;
        if (knowledgeSyncBusy) {
          timer = setTimeout(pollKnowledgeSync, 4000);
        }
      }
    }

    void pollKnowledgeSync();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [knowledgeSyncBusy]);

  return (
    <>
      <aside className={`sidebar${open ? " sidebar-panel-open" : ""}`}>
        <div className="sidebar-header">
          <div className="brand-row">
            <div className="brand-menu-wrap" ref={brandMenuRef}>
              <button
                type="button"
                className={`brand brand-menu-btn${brandMenuOpen ? " is-open" : ""}`}
                title={projectTitle}
                aria-label={`${projectTitle} 메뉴`}
                aria-haspopup="menu"
                aria-expanded={brandMenuOpen}
                onClick={toggleBrandMenu}
              >
                <span className="brand-menu-label">
                  <BrandTitle title={projectTitle} />
                </span>
                <ChevronIcon className="brand-menu-chevron" />
              </button>
              {brandMenuOpen && (
                <div className="brand-menu" role="menu" aria-label={`${projectTitle} 메뉴`}>
                  <div className="brand-menu-user" title={userId}>
                    {userId}
                  </div>
                  <button
                    type="button"
                    className="brand-menu-item"
                    role="menuitem"
                    disabled={!knowledgeGraphEnabled}
                    title={
                      knowledgeGraphEnabled
                        ? "Conversation Map 보기"
                        : "Conversation Map이 꺼져 있습니다"
                    }
                    onClick={openKnowledgeGraph}
                  >
                    <KnowledgeGraphIcon className="sidebar-icon" />
                    <span>Graph</span>
                  </button>
                </div>
              )}
            </div>
            <div className="sidebar-header-actions">
              <button
                type="button"
                className="sidebar-close-btn"
                aria-label="메뉴 닫기"
                onClick={onClose}
              >
                <CloseIcon className="sidebar-icon" />
              </button>
              {onCollapse && (
                <button
                  type="button"
                  className="brand-collapse-btn"
                  aria-label="사이드바 숨기기"
                  title="사이드바 숨기기"
                  onClick={() => {
                    collapseSettings();
                    onCollapse();
                  }}
                >
                  <SidebarToggleIcon className="sidebar-icon" />
                </button>
              )}
              <button
                type="button"
                className={`brand-search-btn${searchOpen ? " is-active" : ""}`}
                aria-label="이전 task 검색"
                aria-pressed={searchOpen}
                title="검색"
                onClick={toggleSearch}
              >
                <SearchIcon className="sidebar-icon" />
              </button>
              <button
                type="button"
                className="brand-logout-btn"
                aria-label="나가기"
                title="나가기"
                onClick={onLogout}
              >
                <LogoutIcon className="sidebar-icon" />
              </button>
            </div>
          </div>
          {searchOpen && (
            <div className="task-search">
              <SearchIcon className="task-search-icon" />
              <input
                ref={searchInputRef}
                type="search"
                className="task-search-input"
                value={searchQuery}
                placeholder="이전 task 검색"
                aria-label="이전 task 검색"
                autoComplete="off"
                onChange={(e) => setSearchQuery(e.target.value)}
              />
              {searchQuery && (
                <button
                  type="button"
                  className="task-search-clear"
                  aria-label="검색어 지우기"
                  onClick={() => {
                    setSearchQuery("");
                    searchInputRef.current?.focus();
                  }}
                >
                  <CloseIcon className="sidebar-icon" />
                </button>
              )}
            </div>
          )}
        </div>

        <button
          type="button"
          className="sidebar-menu-btn"
          onClick={() => {
            collapseSettings();
            onNewTask();
          }}
        >
          <NewTaskIcon className="sidebar-icon" />
          <span>New task</span>
        </button>

        {config?.is_admin && onOpenDashboard && (
          <button
            type="button"
            className="sidebar-menu-btn"
            onClick={() => {
              collapseSettings();
              onOpenDashboard();
            }}
          >
            <DashboardIcon className="sidebar-icon" />
            <span>Dashboard</span>
          </button>
        )}

        <div className="task-list">
          {searchActive && searchError && (
            <div className="task-search-status is-error">{searchError}</div>
          )}
          {searchActive && !searchError && searchBusy && visibleTasks.length === 0 && (
            <div className="task-search-status">검색 중…</div>
          )}
          {searchActive &&
            !searchError &&
            !searchBusy &&
            visibleTasks.length === 0 && (
              <div className="task-search-status">검색 결과가 없습니다</div>
            )}
          {pinnedTasks.length > 0 && (
            <div className="task-list-section">
              <div className="section-label">{searchActive ? "검색 결과" : "Pinned"}</div>
              {pinnedTasks.map((task) => renderTask(task, true))}
            </div>
          )}
          {regularTasks.length > 0 && (
            <div className="task-list-section">
              {searchActive && pinnedTasks.length === 0 && (
                <div className="section-label">검색 결과</div>
              )}
              {!searchActive && pinnedTasks.length > 0 && (
                <div className="section-label">Tasks</div>
              )}
              {regularTasks.map((task) => renderTask(task))}
            </div>
          )}
        </div>

        <button
          ref={modelBtnRef}
          type="button"
          className={`sidebar-menu-btn${drawer === "model" ? " is-active" : ""}`}
          aria-expanded={drawer === "model"}
          aria-haspopup="dialog"
          title={modelName || "Model"}
          disabled={!activeTask}
          onClick={() => {
            setSettingsExpanded(false);
            setLlmGatewayOpen(false);
            if (drawer === "model") {
              onCloseDrawer();
            } else {
              onOpenDrawer("model");
            }
          }}
        >
          <ModelIcon className="sidebar-icon" />
          <span>{modelName || "Model"}</span>
        </button>

        <div
          ref={settingsSectionRef}
          className={`sidebar-section${settingsExpanded ? " is-expanded" : ""}`}
        >
          <button
            type="button"
            className={`section-toggle${settingsExpanded ? " is-active" : ""}`}
            aria-expanded={settingsExpanded}
            aria-haspopup="menu"
            onClick={() => {
              if (settingsExpanded) {
                collapseSettings();
                return;
              }
              setBrandMenuOpen(false);
              onCloseDrawer();
              setSettingsExpanded(true);
            }}
          >
            <SettingsIcon className="sidebar-icon" />
            <span>Settings</span>
            <ChevronIcon className="section-chevron" />
          </button>
          {settingsExpanded && (
            <div
              className="sidebar-section-body sidebar-settings-menu"
              role="menu"
              aria-label="Settings"
              style={settingsMenuMaxHeight ? { maxHeight: settingsMenuMaxHeight } : undefined}
            >
              <button
                ref={skillBtnRef}
                type="button"
                className={`sidebar-menu-btn${drawer === "skill" ? " is-active" : ""}`}
                aria-expanded={drawer === "skill"}
                aria-haspopup="dialog"
                onClick={() => toggleDrawer("skill")}
                disabled={!activeTask}
              >
                <SkillIcon className="sidebar-icon" />
                <span>Skill ({skills.length})</span>
              </button>
              <button
                ref={mcpBtnRef}
                type="button"
                className={`sidebar-menu-btn${drawer === "mcp" ? " is-active" : ""}`}
                aria-expanded={drawer === "mcp"}
                aria-haspopup="dialog"
                onClick={() => toggleDrawer("mcp")}
                disabled={!activeTask}
              >
                <McpIcon className="sidebar-icon" />
                <span>MCP ({mcpServers.length})</span>
              </button>
              <button
                type="button"
                className={`sidebar-menu-btn${documentsOpen ? " is-active" : ""}`}
                aria-expanded={documentsOpen}
                aria-haspopup="dialog"
                title="Documents"
                onClick={() => {
                  onCloseDrawer();
                  setDocumentsOpen(true);
                }}
              >
                <DocumentsIcon className="sidebar-icon" />
                <span>Documents</span>
              </button>
              <button
                ref={knowledgeBtnRef}
                type="button"
                className={`sidebar-menu-btn${drawer === "knowledge" || knowledgeSyncBusy ? " is-active" : ""}`}
                aria-expanded={drawer === "knowledge"}
                aria-haspopup="dialog"
                title={knowledgeSyncMessage ?? "Conversation Map"}
                onClick={() => toggleDrawer("knowledge")}
              >
                <KnowledgeGraphIcon className="sidebar-icon" />
                <span>
                  {knowledgeSyncBusy
                    ? "Conversation Map (Syncing…)"
                    : "Conversation Map"}
                </span>
              </button>
              <label className="sidebar-menu-btn settings-toggle">
                <GuardrailIcon className="sidebar-icon" />
                <span>Guardrail</span>
                <input
                  type="checkbox"
                  checked={activeTask?.guardrail_enabled ?? false}
                  disabled={!activeTask}
                  onChange={(e) => {
                    if (!activeTask) return;
                    onPatchTask(activeTask.id, {
                      guardrail_enabled: e.target.checked,
                    });
                    handleSettingApplied();
                  }}
                />
              </label>
              <label className="sidebar-menu-btn settings-toggle">
                <MemoryIcon className="sidebar-icon" />
                <span>Memory</span>
                <input
                  type="checkbox"
                  checked={activeTask?.memory_enabled ?? true}
                  disabled={!activeTask}
                  onChange={(e) => {
                    if (!activeTask) return;
                    onPatchTask(activeTask.id, {
                      memory_enabled: e.target.checked,
                    });
                    handleSettingApplied();
                  }}
                />
              </label>
              <div className="sidebar-menu-btn settings-toggle">
                <button
                  type="button"
                  className="sidebar-llm-gateway-open"
                  disabled={!activeTask}
                  title="LLM Gateway URL/Key 설정"
                  onClick={() => setLlmGatewayOpen(true)}
                >
                  <LlmGatewayIcon className="sidebar-icon" />
                  <span>LLM Gateway</span>
                </button>
                <input
                  type="checkbox"
                  checked={llmGatewayEnabled}
                  disabled={
                    !activeTask ||
                    (!llmGatewayEnabled &&
                      !Boolean(config?.llm_gateway_configured))
                  }
                  title={
                    llmGatewayEnabled
                      ? "모든 태스크에서 LLM Gateway 끄기"
                      : Boolean(config?.llm_gateway_configured)
                        ? "모든 태스크에서 LLM Gateway 켜기"
                        : "먼저 LLM Gateway 이름으로 설정을 여세요"
                  }
                  onChange={(e) => {
                    if (!activeTask) return;
                    const next = e.target.checked;
                    if (next && !Boolean(config?.llm_gateway_configured)) {
                      e.preventDefault();
                      setLlmGatewayOpen(true);
                      return;
                    }
                    void onPatchTask(activeTask.id, {
                      llm_gateway_enabled: next,
                    });
                    handleSettingApplied();
                  }}
                />
              </div>
              <button
                ref={appearanceBtnRef}
                type="button"
                className={`sidebar-menu-btn${drawer === "appearance" ? " is-active" : ""}`}
                aria-expanded={drawer === "appearance"}
                aria-haspopup="dialog"
                onClick={() => toggleDrawer("appearance")}
              >
                <AppearanceIcon className="sidebar-icon" />
                <span>Appearance ({themeToLabel(theme)})</span>
              </button>
            </div>
          )}
        </div>

        {onSidebarResizeStart && (
          <div
            className={`sidebar-resizer${sidebarResizing ? " is-active" : ""}`}
            role="separator"
            aria-orientation="vertical"
            aria-label="Resize task panel"
            title="Drag to resize · double-click to reset"
            onPointerDown={onSidebarResizeStart}
            onDoubleClick={onSidebarResizeReset}
          />
        )}
      </aside>

      {drawer === "skill" && config && activeTask && (
        <ConfigDrawer
          title="Skill"
          options={config.skills}
          selected={skills}
          anchorEl={skillBtnRef.current}
          onChange={(next) => activeTask && onPatchTask(activeTask.id, { skills: next })}
          onClose={handleDrawerClose}
        />
      )}
      {drawer === "mcp" && config && activeTask && (
        <ConfigDrawer
          title="MCP"
          options={config.mcp_servers}
          selected={mcpServers}
          anchorEl={mcpBtnRef.current}
          onChange={async (next) => {
            if (!activeTask) return;
            const enablingNotion =
              next.includes("notion-remote") &&
              !mcpServers.includes("notion-remote");
            await onPatchTask(activeTask.id, { mcp_servers: next });
            if (
              enablingNotion &&
              !(config.notion_connected && config.notion_fresh)
            ) {
              setNotionError(null);
              setNotionBusy(true);
              try {
                await connectMcpOAuth("notion");
                if (onRefreshConfig) await onRefreshConfig();
              } catch (err) {
                setNotionError(err instanceof Error ? err.message : String(err));
              } finally {
                setNotionBusy(false);
              }
            }
          }}
          onClose={handleDrawerClose}
          footer={
            mcpServers.includes("notion-remote") ? (
              <OAuthMcpFooter
                label="Notion"
                mcpName="notion-remote"
                connected={Boolean(config.notion_connected)}
                fresh={Boolean(config.notion_fresh)}
                busy={notionBusy}
                error={notionError}
                onConnect={async () => {
                  setNotionError(null);
                  setNotionBusy(true);
                  try {
                    await connectMcpOAuth("notion");
                    if (onRefreshConfig) await onRefreshConfig();
                  } catch (err) {
                    setNotionError(
                      err instanceof Error ? err.message : String(err),
                    );
                  } finally {
                    setNotionBusy(false);
                  }
                }}
                onDisconnect={async () => {
                  setNotionError(null);
                  setNotionBusy(true);
                  try {
                    await api.disconnectOAuthMcp("notion");
                    if (onRefreshConfig) await onRefreshConfig();
                  } catch (err) {
                    setNotionError(
                      err instanceof Error ? err.message : String(err),
                    );
                  } finally {
                    setNotionBusy(false);
                  }
                }}
              />
            ) : null
          }
        />
      )}
      {drawer === "model" && config && activeTask && (
        <ConfigDrawer
          title={llmGatewayEnabled ? "Model (LLM Gateway)" : "Model"}
          options={modelOptions}
          selected={modelName ? [modelName] : []}
          mode="single"
          anchorEl={modelBtnRef.current}
          onChange={(next) =>
            activeTask && next[0] && onPatchTask(activeTask.id, { model_name: next[0] })
          }
          onClose={onCloseDrawer}
        />
      )}
      {drawer === "appearance" && (
        <ConfigDrawer
          title="Appearance"
          options={[...THEME_OPTIONS]}
          selected={[themeToLabel(theme)]}
          mode="single"
          anchorEl={appearanceBtnRef.current}
          onChange={(next) => {
            if (next[0]) setTheme(labelToTheme(next[0]));
          }}
          onClose={handleDrawerClose}
        />
      )}
      {drawer === "knowledge" && (
        <ConfigDrawer
          title="Conversation Map"
          options={[
            ...KNOWLEDGE_ACTIONS,
            knowledgeGraphEnabled ? "On" : "Off",
          ]}
          selected={[]}
          mode="single"
          anchorEl={knowledgeBtnRef.current}
          onChange={(next) => {
            if (next[0]) void handleKnowledgeAction(next[0]);
          }}
          onClose={handleDrawerClose}
        />
      )}

      {knowledgeGraphOpen && (
        <KnowledgeGraphModal
          userId={userId}
          title={`${brandTitle} Conversation Map`}
          onClose={() => setKnowledgeGraphOpen(false)}
        />
      )}

      {llmGatewayOpen && activeTask && (
        <LlmGatewayModal
          enabled={llmGatewayEnabled}
          isAdmin={Boolean(config?.is_admin)}
          gatewayConfigured={Boolean(config?.llm_gateway_configured)}
          onSaved={async () => {
            await onRefreshConfig?.();
          }}
          onClose={() => {
            setLlmGatewayOpen(false);
            setSettingsExpanded(false);
            onCloseDrawer();
          }}
        />
      )}

      {documentsOpen && (
        <DocumentsListModal onClose={() => setDocumentsOpen(false)} />
      )}
      {knowledgeSyncPopupOpen && (
        <SyncProgressModal
          title={knowledgeSyncTitle}
          busy={knowledgeSyncBusy}
          message={knowledgeSyncMessage}
          onClose={() => setKnowledgeSyncPopupOpen(false)}
        />
      )}
    </>
  );
}
