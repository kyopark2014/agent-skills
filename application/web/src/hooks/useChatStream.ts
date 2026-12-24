import { useCallback, useRef, useState } from "react";
import type { ContextBreakdown, ToolEvent } from "../types";
import { uiError, uiLog, uiWarn } from "../debug";
import { chatService } from "../services/chatService";
import { appDataService } from "../services/appDataService";
import { notifyVaultMutatedFromToolResult } from "../vaultRefresh";

const TOOL_INPUT_INFO_RE = /^Tool: .+?, Input:/s;
const TOOL_RESULT_INFO_RE = /^Tool Result: /s;

function isPlaceholderToolId(toolUseId: string | undefined, tool: string | undefined): boolean {
  if (!toolUseId) return true;
  return !!tool && toolUseId === tool;
}

function upsertToolEvent(prev: ToolEvent[], incoming: ToolEvent): ToolEvent[] {
  // Stamp receive time once; a repeated tool event (args arrive after the call
  // starts) keeps the original time so the duration measures call -> result.
  const existing =
    incoming.type === "tool" || incoming.type === "tool_result"
      ? prev.find(
          (e) =>
            e.type === incoming.type &&
            e.toolUseId &&
            e.toolUseId === incoming.toolUseId,
        )
      : undefined;
  const event: ToolEvent = {
    ...incoming,
    receivedAt: existing?.receivedAt ?? incoming.receivedAt ?? Date.now(),
  };
  if (event.type === "info") {
    const data = event.data ?? "";
    if (TOOL_INPUT_INFO_RE.test(data) || TOOL_RESULT_INFO_RE.test(data)) {
      return prev;
    }
  }
  if (event.type === "tool" || event.type === "tool_result") {
    const placeholder =
      event.type === "tool" && isPlaceholderToolId(event.toolUseId, event.tool);
    if (event.toolUseId && !placeholder) {
      const idx = prev.findIndex(
        (e) => e.type === event.type && e.toolUseId === event.toolUseId,
      );
      if (idx >= 0) {
        const next = [...prev];
        next[idx] = event;
        return next;
      }
    }
    // Only fold into a card that still has no real id. A finished call of the
    // same tool keeps its own card.
    if (event.type === "tool" && event.tool) {
      for (let i = prev.length - 1; i >= 0; i -= 1) {
        const existing = prev[i];
        if (existing.type !== "tool" || existing.tool !== event.tool) continue;
        if (isPlaceholderToolId(existing.toolUseId, existing.tool)) {
          const next = [...prev];
          next[i] = placeholder
            ? { ...existing, ...event, receivedAt: existing.receivedAt ?? event.receivedAt }
            : { ...event, receivedAt: existing.receivedAt ?? event.receivedAt };
          return next;
        }
        break;
      }
    }
  }
  return [...prev, event];
}

function appendTextSegment(prev: ToolEvent[], text: string): ToolEvent[] {
  const trimmed = text.trim();
  if (!trimmed) return prev;
  const last = prev[prev.length - 1];
  if (last?.type === "text" && last.data === trimmed) return prev;
  return [...prev, { type: "text", data: trimmed }];
}

function isSegmentReset(previous: string, next: string): boolean {
  if (!previous.trim()) return false;
  if (!next) return true;
  return !next.startsWith(previous);
}

function isAbortError(err: unknown): boolean {
  return (
    (err instanceof DOMException && err.name === "AbortError") ||
    (err instanceof Error && err.name === "AbortError")
  );
}

export interface ChatFinalMessage {
  content: string;
  images: string[];
  tool_events: ToolEvent[];
  stopped?: boolean;
  elapsedSeconds?: number;
}

interface TaskStreamState {
  text: string;
  events: ToolEvent[];
  context?: ContextBreakdown;
}

const EMPTY_STREAM: TaskStreamState = { text: "", events: [] };

export function useChatStream() {
  const [streamsByTaskId, setStreamsByTaskId] = useState<
    Record<string, TaskStreamState>
  >({});
  const streamTextRefs = useRef<Record<string, string>>({});
  const streamingTaskIdsRef = useRef<Set<string>>(new Set());
  const abortControllersRef = useRef<Record<string, AbortController>>({});

  const patchStream = useCallback(
    (taskId: string, updater: (prev: TaskStreamState) => TaskStreamState) => {
      setStreamsByTaskId((prev) => {
        const current = prev[taskId] ?? EMPTY_STREAM;
        return { ...prev, [taskId]: updater(current) };
      });
    },
    [],
  );

  const stopMessage = useCallback((taskId: string): boolean => {
    const controller = abortControllersRef.current[taskId];
    uiLog("chat:stop", { taskId, hasStream: Boolean(controller) });
    // A refresh keeps the agent running without this page's stream. Cancel
    // still has to reach the server so Stop does not no-op.
    void appDataService.cancelTaskRun(taskId).catch((err) => {
      uiWarn("chat:cancel failed", err);
    });
    if (!controller) return false;
    controller.abort();
    return true;
  }, []);

  const sendMessage = useCallback(
    async (
      taskId: string,
      prompt: string,
      onDone: (final?: ChatFinalMessage) => void | Promise<void>,
      files: string[] = [],
    ) => {
      if (streamingTaskIdsRef.current.has(taskId)) {
        uiWarn("chat:send skipped — task already streaming", { taskId });
        return;
      }

      uiLog("chat:send start", { taskId, prompt, files });
      streamingTaskIdsRef.current.add(taskId);
      streamTextRefs.current[taskId] = "";
      setStreamsByTaskId((prev) => ({
        ...prev,
        [taskId]: { text: "", events: [] },
      }));

      const controller = new AbortController();
      abortControllersRef.current[taskId] = controller;
      const startedAt = Date.now();
      let localEvents: ToolEvent[] = [];
      let finalMessage: ChatFinalMessage | undefined;

      const flushTextSegment = () => {
        const text = (streamTextRefs.current[taskId] ?? "").trim();
        if (!text) return;
        localEvents = appendTextSegment(localEvents, text);
        patchStream(taskId, (s) => ({
          ...s,
          text: "",
          events: localEvents,
        }));
        streamTextRefs.current[taskId] = "";
      };

      const teardownStreaming = () => {
        streamingTaskIdsRef.current.delete(taskId);
        delete streamTextRefs.current[taskId];
        delete abortControllersRef.current[taskId];
        setStreamsByTaskId((prev) => {
          if (!(taskId in prev)) return prev;
          const next = { ...prev };
          delete next[taskId];
          return next;
        });
      };

      try {
        for await (const event of chatService.streamChat(
          taskId,
          prompt,
          files,
          controller.signal,
        )) {
          if (event.type === "token" && event.data !== undefined) {
            const previous = streamTextRefs.current[taskId] ?? "";
            const next = event.data;
            if (isSegmentReset(previous, next)) {
              flushTextSegment();
            }
            streamTextRefs.current[taskId] = next;
            patchStream(taskId, (s) => ({ ...s, text: next }));
          } else if (event.type === "text" && event.data) {
            localEvents = appendTextSegment(localEvents, event.data);
            patchStream(taskId, (s) => ({
              ...s,
              text: "",
              events: localEvents,
            }));
            streamTextRefs.current[taskId] = "";
          } else if (event.type === "tool") {
            flushTextSegment();
            localEvents = upsertToolEvent(localEvents, event as ToolEvent);
            patchStream(taskId, (s) => ({
              ...s,
              events: localEvents,
            }));
          } else if (event.type === "tool_result" || event.type === "info") {
            localEvents = upsertToolEvent(localEvents, event as ToolEvent);
            patchStream(taskId, (s) => ({
              ...s,
              events: localEvents,
            }));
            if (event.type === "tool_result") {
              const toolEvent = event as ToolEvent;
              const prior =
                localEvents.find(
                  (e) =>
                    e.type === "tool" &&
                    e.toolUseId &&
                    e.toolUseId === toolEvent.toolUseId,
                ) ??
                localEvents.find(
                  (e) => e.type === "tool" && e.tool === toolEvent.tool,
                );
              notifyVaultMutatedFromToolResult(
                toolEvent.tool ?? prior?.tool,
                prior?.input ?? toolEvent.input,
              );
            }
          } else if (event.type === "context") {
            const ctx = event.data as unknown as ContextBreakdown | undefined;
            if (ctx && typeof ctx === "object") {
              patchStream(taskId, (s) => ({ ...s, context: ctx }));
            }
          } else if (event.type === "error") {
            const msg = event.data ?? "Unknown error";
            uiError("chat:send stream error", msg);
            finalMessage = {
              content:
                "An error occurred while processing your request. Please try again.",
              images: [],
              tool_events: [],
            };
          } else if (event.type === "done") {
            uiLog("chat:send done event", {
              contentLength: event.content?.length ?? 0,
              images: event.images?.length ?? 0,
              toolEvents: event.tool_events?.length ?? 0,
            });
            finalMessage = {
              content: event.content ?? "",
              images: event.images ?? [],
              tool_events: event.tool_events ?? [],
            };
          }
        }

        if (!finalMessage) {
          const partial = (streamTextRefs.current[taskId] ?? "").trim();
          uiError("chat:send stream closed before done", {
            partialLength: partial.length,
          });
          finalMessage = {
            content: partial
              ? `${partial}\n\nError: Connection closed before the response completed. Try again or refresh messages.`
              : "Error: Connection closed before the response completed. The agent may still be running — refresh or try again.",
            images: [],
            tool_events: localEvents,
          };
        }
      } catch (err) {
        if (isAbortError(err) || controller.signal.aborted) {
          flushTextSegment();
          const elapsedSeconds = Math.max(
            1,
            Math.round((Date.now() - startedAt) / 1000),
          );
          const notice = `You stopped after ${elapsedSeconds}s`;
          uiLog("chat:send aborted", { taskId, elapsedSeconds });
          // Keep text segments in tool_events so AI ↔ Tool order stays interleaved.
          // Only the stop notice goes in content (rendered after the timeline).
          finalMessage = {
            content: notice,
            images: [],
            tool_events: localEvents,
            stopped: true,
            elapsedSeconds,
          };
        } else {
          uiError("chat:send failed", err);
          finalMessage = {
            content:
              "An error occurred while processing your request. Please try again.",
            images: [],
            tool_events: [],
          };
        }
      } finally {
        // Call onDone first so setMessages is scheduled in this same turn,
        // then tear down streaming — React 18 batches both into one commit
        // and avoids an empty frame between stream UI and the final bubble.
        let refresh: void | Promise<void> | undefined = undefined;
        try {
          uiLog("chat:send refreshing messages");
          refresh = onDone(finalMessage);
        } catch (err) {
          uiWarn("chat:send refresh failed", err);
        } finally {
          teardownStreaming();
        }
        try {
          await refresh;
          uiLog("chat:send refresh complete");
        } catch (err) {
          uiWarn("chat:send refresh failed", err);
        } finally {
          uiLog("chat:send finished", { taskId });
        }
      }
    },
    [patchStream],
  );

  const getStreamForTask = useCallback(
    (taskId: string | null) => {
      if (!taskId) {
        return {
          streaming: false,
          streamText: "",
          streamEvents: [] as ToolEvent[],
          context: undefined as ContextBreakdown | undefined,
        };
      }
      const stream = streamsByTaskId[taskId];
      if (!stream) {
        return {
          streaming: false,
          streamText: "",
          streamEvents: [] as ToolEvent[],
          context: undefined as ContextBreakdown | undefined,
        };
      }
      return {
        streaming: true,
        streamText: stream.text,
        streamEvents: stream.events,
        context: stream.context,
      };
    },
    [streamsByTaskId],
  );

  return { getStreamForTask, sendMessage, stopMessage };
}
