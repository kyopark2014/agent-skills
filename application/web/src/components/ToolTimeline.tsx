import { useEffect, useRef, useState } from "react";
import type { ToolEvent } from "../types";
import {
  bareToolName,
  countResultLines,
  formatDuration,
  isToolResultError,
  type ToolIconKind,
  progressForTool,
  serverFromToolName,
  targetForEvent,
  toDoneLabel,
  toolIconKind,
} from "../utils/agentActivity";
import { McpAppFrame } from "./McpAppFrame";
import {
  formatToolInput,
  formatToolPayload,
  skillNameFromEvent,
} from "./ToolCallCard";

interface Props {
  events: ToolEvent[];
  /** True while the run is still streaming; unfinished calls show a spinner. */
  live?: boolean;
}

interface TimelineStep {
  key: string;
  call?: ToolEvent;
  result?: ToolEvent;
  info?: ToolEvent;
}

/** Merge tool / tool_result pairs (by toolUseId, else by name) into one row each. */
export function buildTimelineSteps(events: ToolEvent[]): TimelineStep[] {
  const steps: TimelineStep[] = [];
  const byId = new Map<string, TimelineStep>();

  events.forEach((event, index) => {
    if (event.type === "text") return;
    if (event.type === "info") {
      steps.push({ key: `info-${index}`, info: event });
      return;
    }
    if (event.type === "tool") {
      const step: TimelineStep = {
        key: event.toolUseId || `tool-${index}`,
        call: event,
      };
      if (event.toolUseId) byId.set(event.toolUseId, step);
      steps.push(step);
      return;
    }
    // tool_result
    let target = event.toolUseId ? byId.get(event.toolUseId) : undefined;
    if (!target && !event.toolUseId) {
      target = [...steps]
        .reverse()
        .find((s) => s.call && !s.result && s.call.tool === event.tool);
    }
    if (target) {
      target.result = event;
    } else {
      steps.push({ key: event.toolUseId || `result-${index}`, result: event });
    }
  });
  return steps;
}

function stepLabel(step: TimelineStep): string {
  if (step.info) return "정보";
  const base = step.call ?? step.result!;
  const label = progressForTool(base);
  return step.result ? toDoneLabel(label, isToolResultError(step.result)) : label;
}

/** Right-aligned meta: "1.2s · 120줄". Duration only exists for live streams. */
function stepMeta(step: TimelineStep): string {
  const parts: string[] = [];
  const start = step.call?.receivedAt;
  const end = step.result?.receivedAt;
  if (start !== undefined && end !== undefined) {
    const d = formatDuration(end - start);
    if (d) parts.push(d);
  }
  if (step.result && !step.result.mcpApp) {
    const lines = countResultLines(step.result.data);
    if (lines !== undefined && lines > 0) parts.push(`${lines}줄`);
  }
  return parts.join(" · ");
}

/** Sub-text under the target: which MCP server ran it. */
function stepServer(step: TimelineStep): string | undefined {
  const base = step.call ?? step.result;
  if (!base) return undefined;
  return base.mcpServer ?? serverFromToolName(base.tool);
}

const ICON_PATHS: Record<ToolIconKind, string[]> = {
  web: [
    "M8 1.8a6.2 6.2 0 1 0 0 12.4A6.2 6.2 0 0 0 8 1.8z",
    "M1.9 8h12.2",
    "M8 1.8c1.8 1.7 2.7 3.8 2.7 6.2S9.8 12.5 8 14.2C6.2 12.5 5.3 10.4 5.3 8S6.2 3.5 8 1.8z",
  ],
  search: ["M7 2.2a4.8 4.8 0 1 0 0 9.6 4.8 4.8 0 0 0 0-9.6z", "M10.6 10.6l3.4 3.4"],
  "file-read": [
    "M4 1.8h5l3.2 3.2v9.2H4z",
    "M9 1.8V5h3.2",
    "M6 8.2h4.2M6 10.6h4.2",
  ],
  "file-write": [
    "M4 1.8h5l3.2 3.2v3",
    "M9 1.8V5h3.2",
    "M4 1.8v12.4h4",
    "M9.2 14l.5-2 3.6-3.6 1.5 1.5L11.2 13.5z",
  ],
  terminal: ["M2 3h12v10H2z", "M4.8 6.2l2 1.8-2 1.8", "M8.4 10h3"],
  code: ["M5.6 4.6L2.2 8l3.4 3.4", "M10.4 4.6L13.8 8l-3.4 3.4", "M9 3.2L7 12.8"],
  upload: ["M8 10.4V2.6", "M5 5.4l3-3 3 3", "M2.6 10v3.4h10.8V10"],
  note: ["M3 2.4h8.2a1.8 1.8 0 0 1 1.8 1.8v9.4H4.8A1.8 1.8 0 0 1 3 11.8z", "M3 11.8a1.8 1.8 0 0 1 1.8-1.8H13", "M6 5.4h4.4"],
  memory: [
    "M5.6 2.4a2.6 2.6 0 0 0-2.6 2.8 2.6 2.6 0 0 0-.2 4.4 2.5 2.5 0 0 0 2.8 3.4A2.2 2.2 0 0 0 8 13.5V3.4a1.7 1.7 0 0 0-2.4-1z",
    "M10.4 2.4a2.6 2.6 0 0 1 2.6 2.8 2.6 2.6 0 0 1 .2 4.4 2.5 2.5 0 0 1-2.8 3.4A2.2 2.2 0 0 1 8 13.5",
  ],
  clock: ["M8 1.8a6.2 6.2 0 1 0 0 12.4A6.2 6.2 0 0 0 8 1.8z", "M8 4.6V8l2.4 1.6"],
  image: ["M2 3h12v10H2z", "M2 11l3.6-3.6 3 3 2-2L14 12", "M10.6 5.6a.9.9 0 1 0 0 .01"],
  load: ["M8 2.2v7.4", "M5 6.8l3 3 3-3", "M2.6 10v3.4h10.8V10"],
  generic: [
    "M10.5 2a3.5 3.5 0 0 0-3.3 4.6L2.5 11.3a1.4 1.4 0 0 0 2 2l4.7-4.7A3.5 3.5 0 0 0 13.8 5l-2 2-1.8-.5-.5-1.8 2-2A3.5 3.5 0 0 0 10.5 2z",
  ],
};

function StepIcon({ kind, tool }: { kind: "skill" | "tool"; tool?: string }) {
  const paths =
    kind === "skill" ? ["M9 1.5 3.5 9H8l-1 5.5L12.5 7H8z"] : ICON_PATHS[toolIconKind(tool)];
  return (
    <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true">
      {paths.map((d) => (
        <path
          key={d}
          d={d}
          fill="none"
          stroke="currentColor"
          strokeWidth="1.2"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      ))}
    </svg>
  );
}

function TimelineRow({ step, live }: { step: TimelineStep; live: boolean }) {
  const [open, setOpen] = useState(false);
  const base = step.call ?? step.result ?? step.info!;
  const skill = skillNameFromEvent(base);
  const done = Boolean(step.result) || Boolean(step.info);
  const failed = isToolResultError(step.result);
  const state = failed ? "error" : done ? "done" : live ? "pending" : "idle";
  const expandable = Boolean(step.call || step.result || step.info?.data);
  const target = targetForEvent(base);
  const meta = stepMeta(step);

  return (
    <li className={`tool-timeline-row is-${state}`}>
      <span className="tool-timeline-dot" aria-hidden="true" />
      <button
        type="button"
        className="tool-timeline-line"
        aria-expanded={expandable ? open : undefined}
        disabled={!expandable}
        onClick={() => expandable && setOpen((v) => !v)}
      >
        <span className="tool-timeline-icon">
          <StepIcon kind={skill ? "skill" : "tool"} tool={base.tool} />
        </span>
        <span className="tool-timeline-label">{stepLabel(step)}</span>
        {target ? (
          <span className="tool-timeline-target" title={target}>
            {target}
          </span>
        ) : null}
        <span className="tool-timeline-fill" aria-hidden="true" />
        {meta ? <span className="tool-timeline-meta">{meta}</span> : null}
        {state === "pending" ? (
          <span className="tool-timeline-spinner" aria-hidden="true" />
        ) : null}
        {expandable ? (
          <span
            className={`tool-timeline-chevron${open ? " is-open" : ""}`}
            aria-hidden="true"
          >
            <svg width="12" height="12" viewBox="0 0 12 12">
              <path
                d="M4.5 3 7.5 6 4.5 9"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.4"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </span>
        ) : null}
      </button>
      {open ? (
        <div className="tool-timeline-body">
          {step.call ? (
            <>
              <div className="tool-timeline-body-title">
                {bareToolName(step.call.tool)}
                {stepServer(step) ? ` (${stepServer(step)})` : ""} — 입력
              </div>
              <pre>{formatToolInput(step.call.input)}</pre>
            </>
          ) : null}
          {step.result ? (
            <>
              <div className="tool-timeline-body-title">결과</div>
              <pre>{formatToolPayload(step.result.data)}</pre>
            </>
          ) : null}
          {step.info ? <pre>{formatToolPayload(step.info.data)}</pre> : null}
        </div>
      ) : null}
    </li>
  );
}

function appOf(step: TimelineStep) {
  const app = step.result?.mcpApp;
  return app && (app.html || (app.resourceUri && app.mcpServer)) ? app : null;
}

function summaryText(steps: TimelineStep[]): string {
  const tools = steps.filter((s) => s.call || s.result).length;
  const skills = steps.filter((s) => {
    const base = s.call ?? s.result;
    return base ? Boolean(skillNameFromEvent(base)) : false;
  }).length;
  const parts = [`${tools}개의 도구`];
  if (skills > 0) parts.push(`${skills}개의 스킬`);
  let text = `${parts.join(" · ")} 사용됨`;
  // Wall time from the first call to the last result (live streams only).
  const starts = steps.flatMap((s) => (s.call?.receivedAt ? [s.call.receivedAt] : []));
  const ends = steps.flatMap((s) => (s.result?.receivedAt ? [s.result.receivedAt] : []));
  if (starts.length > 0 && ends.length > 0) {
    const total = formatDuration(Math.max(...ends) - Math.min(...starts));
    if (total) text += ` · ${total}`;
  }
  return text;
}

export function ToolTimeline({ events, live = false }: Props) {
  // Expanded while the run is streaming; folds into a one-line summary once done.
  const [open, setOpen] = useState(live);
  const wasLive = useRef(live);
  useEffect(() => {
    if (wasLive.current && !live) setOpen(false);
    wasLive.current = live;
  }, [live]);

  const steps = buildTimelineSteps(events);
  if (steps.length === 0) return null;
  // MCP App UIs render below the card so they stay visible when it is folded.
  const apps = steps.flatMap((step) => {
    const app = appOf(step);
    return app ? [{ key: step.key, app }] : [];
  });

  return (
    <div className="tool-timeline-wrap">
      <div className={`tool-timeline${live ? " is-live" : " is-summary"}`}>
        <button
          type="button"
          className="tool-timeline-header"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
        >
          {live ? (
            <>
              <span
                className={`tool-timeline-chevron${open ? " is-open" : ""}`}
                aria-hidden="true"
              >
                <Chevron />
              </span>
              <span>도구 실행 {steps.length}단계</span>
            </>
          ) : (
            <>
              <span className="tool-timeline-summary-text">
                {summaryText(steps)}
              </span>
              <span
                className={`tool-timeline-chevron${open ? " is-open" : ""}`}
                aria-hidden="true"
              >
                <Chevron />
              </span>
            </>
          )}
        </button>
        {open ? (
          <ol className="tool-timeline-list">
            {steps.map((step) => (
              <TimelineRow key={step.key} step={step} live={live} />
            ))}
          </ol>
        ) : null}
      </div>
      {apps.map(({ key, app }) => (
        <McpAppFrame key={key} app={app} />
      ))}
    </div>
  );
}

function Chevron() {
  return (
    <svg width="12" height="12" viewBox="0 0 12 12">
      <path
        d="M4.5 3 7.5 6 4.5 9"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}
