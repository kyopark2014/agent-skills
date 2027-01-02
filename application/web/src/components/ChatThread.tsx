import { useCallback, useEffect, useRef, type ReactNode } from "react";
import type { Message, ToolEvent } from "../types";
import { MessageBubble, MessageFromRecord } from "./MessageBubble";
import { MenuIcon, SidebarToggleIcon } from "./SidebarIcons";

const SCROLL_THRESHOLD_PX = 64;

function isNearBottom(el: HTMLElement): boolean {
  return el.scrollHeight - el.scrollTop - el.clientHeight <= SCROLL_THRESHOLD_PX;
}

interface Props {
  messages: Message[];
  streaming: boolean;
  loading?: boolean;
  streamText: string;
  streamEvents: ToolEvent[];
  taskTitle: string;
  onMenuClick?: () => void;
  sidebarHidden?: boolean;
  /** Show the context breakdown under each reply. */
  showContextUsage?: boolean;
  footer?: ReactNode;
}

export function ChatThread({
  messages,
  streaming,
  loading = false,
  streamText,
  streamEvents,
  taskTitle,
  onMenuClick,
  sidebarHidden = false,
  showContextUsage = false,
  footer,
}: Props) {
  const bottomRef = useRef<HTMLDivElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const shouldAutoScrollRef = useRef(true);

  const updateAutoScroll = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    shouldAutoScrollRef.current = isNearBottom(el);
  }, []);

  const taskId = messages[0]?.task_id ?? null;

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    el.addEventListener("scroll", updateAutoScroll, { passive: true });
    return () => el.removeEventListener("scroll", updateAutoScroll);
  }, [updateAutoScroll]);

  useEffect(() => {
    shouldAutoScrollRef.current = true;
    bottomRef.current?.scrollIntoView({ behavior: "auto" });
  }, [taskId]);

  useEffect(() => {
    if (!shouldAutoScrollRef.current) return;
    bottomRef.current?.scrollIntoView({
      behavior: streaming ? "auto" : "smooth",
    });
  }, [messages, streamText, streamEvents, streaming]);

  return (
    <>
      <header className="main-header">
        <button
          type="button"
          className="menu-btn"
          aria-label={sidebarHidden ? "사이드바 열기" : "메뉴 열기"}
          title={sidebarHidden ? "사이드바 열기" : "메뉴 열기"}
          onClick={onMenuClick}
        >
          {sidebarHidden ? (
            <SidebarToggleIcon className="sidebar-icon" />
          ) : (
            <MenuIcon className="sidebar-icon" />
          )}
        </button>
        <span className="main-header-title">{taskTitle}</span>
      </header>
      <div className="chat-scroll" ref={scrollRef}>
        <div className="chat-thread">
          {loading ? (
            <div className="chat-messages-loading" role="status" aria-live="polite">
              <div className="sync-progress-spinner" aria-hidden="true" />
              <p>메시지를 불러오는 중…</p>
            </div>
          ) : (
            <>
          {messages.length === 0 && !streaming && (
            <div className="empty-state">
              <p className="empty-state-title">Amazon Bedrock AgentCore 기반 에이전트입니다.</p>
              <p className="empty-state-sub">
                Settings에서 Skill과 MCP를, 입력창에서 모델을 고르고 대화를 시작하세요.
              </p>
            </div>
          )}
          {messages.map((m, i) => (
            <MessageFromRecord
              key={m.id}
              message={m}
              showContext={showContextUsage}
              compactTaskId={
                taskId && !streaming && i === messages.length - 1 ? taskId : undefined
              }
            />
          ))}
          {streaming && messages[messages.length - 1]?.status === "streaming" && (
            <div className="message-row assistant">
              <div className="streaming-indicator" aria-label="Thinking">
                Thinking
                <span className="thinking-ellipsis" aria-hidden="true" />
              </div>
            </div>
          )}
          {streaming && messages[messages.length - 1]?.status !== "streaming" && (
            <>
              {streamEvents.length > 0 || streamText ? (
                <MessageBubble
                  role="assistant"
                  content={streamText}
                  toolEvents={streamEvents}
                  live
                />
              ) : (
                <div className="message-row assistant">
                  <div className="streaming-indicator" aria-label="Thinking">
                    Thinking
                    <span className="thinking-ellipsis" aria-hidden="true" />
                  </div>
                </div>
              )}
            </>
          )}
          <div ref={bottomRef} />
            </>
          )}
        </div>
      </div>
      {footer}
    </>
  );
}
