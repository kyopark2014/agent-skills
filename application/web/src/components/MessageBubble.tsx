import {
  Children,
  isValidElement,
  useEffect,
  useRef,
  useState,
  type MouseEvent,
  type ReactNode,
} from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { ContextBreakdown, Message, ToolEvent } from "../types";
import { ContextBar, fmt } from "./AgentActivityStrip";
import { MermaidBlock } from "./MermaidBlock";
import { ToolTimeline } from "./ToolTimeline";

interface Props {
  role: "user" | "assistant";
  content: string;
  images?: string[];
  toolEvents?: ToolEvent[];
  /** True while this message is still streaming (pending tool calls show a spinner). */
  live?: boolean;
  /** ISO timestamp shown on hover with the copy action. */
  createdAt?: string;
  /** True while a recovered record is still being generated. */
  inProgress?: boolean;
  /** Show this reply's context breakdown. */
  showContext?: boolean;
  /** Set on the latest reply only: shows the Compact button. */
  compactTaskId?: string;
}

interface ContextMenuState {
  x: number;
  y: number;
  markdown: string;
  selectedText: string;
  diagramSvg: SVGSVGElement | null;
}

function normalizeText(value: string): string {
  return value.trim().replace(/\s+/g, " ");
}

function fileNameFromRef(ref: string): string {
  const trimmed = (ref || "").trim();
  if (!trimmed) return "file";
  try {
    // `#`와 `?`는 URL 조각·쿼리일 때만 버린다. 로컬 파일명에 들어 있으면 이름의 일부다.
    let path = trimmed;
    if (/^https?:\/\//i.test(trimmed)) {
      path = new URL(trimmed).pathname;
    }
    const parts = path.split("/");
    return decodeURIComponent(parts[parts.length - 1] || "file");
  } catch {
    const parts = trimmed.split("/");
    return parts[parts.length - 1] || "file";
  }
}

function isHttpImageRef(ref: string): boolean {
  const trimmed = (ref || "").trim();
  if (!/^https?:\/\//i.test(trimmed)) return false;
  const path = trimmed.split("?")[0].split("#")[0].toLowerCase();
  return /\.(png|jpe?g|gif|webp)$/i.test(path) || /\/images\//i.test(path);
}

const DEFAULT_VAULT_URL = "https://vault.my-agentic-ai.click";

/**
 * Rewrite mistaken CF/SPA ``/{user}/vault/*.md`` links to the ob-note vault
 * note viewer: ``{vault}/?note=<path>`` (same as aws-context / agentic-work).
 */
function resolveVaultNoteHref(href: string | undefined): string | undefined {
  if (!href) return href;
  try {
    const url = new URL(href, window.location.origin);
    if (url.searchParams.has("note") || url.searchParams.has("path")) {
      return href;
    }
    if (
      url.searchParams.has("X-Amz-Algorithm") ||
      url.searchParams.has("X-Amz-Signature")
    ) {
      return href;
    }
    const path = decodeURIComponent(url.pathname || "");
    const match = path.match(/^\/[^/]+\/vault\/(.+\.(?:md|markdown))$/i);
    if (!match) return href;
    const notePath = match[1];
    if (!notePath || notePath.includes("..")) return href;
    const vaultHost = (() => {
      try {
        return new URL(DEFAULT_VAULT_URL).hostname.toLowerCase();
      } catch {
        return "vault.my-agentic-ai.click";
      }
    })();
    if ((url.hostname || "").toLowerCase() === vaultHost) {
      return href;
    }
    return `${DEFAULT_VAULT_URL}/?note=${encodeURIComponent(notePath)}`;
  } catch {
    return href;
  }
}

/** Rewrite CloudFront/S3 artifact .md/.json/.csv/.py links to the in-app viewer. */
function resolveArtifactViewerHref(href: string | undefined): string | undefined {
  if (!href) return href;
  try {
    const url = new URL(href, window.location.origin);
    // Keep short-lived S3 presigned GET links as direct downloads.
    if (
      url.searchParams.has("X-Amz-Algorithm") ||
      url.searchParams.has("X-Amz-Signature")
    ) {
      return href;
    }
    let match = url.pathname.match(
      /\/[^/]+\/artifacts\/(.+\.(?:md|markdown|json|csv|py))$/i,
    );
    if (!match) {
      match = url.pathname.match(
        /\/artifacts\/[^/]+\/(.+\.(?:md|markdown|json|csv|py))$/i,
      );
    }
    if (!match) return href;
    const rest = decodeURIComponent(match[1]);
    if (!rest || rest.includes("..")) return href;
    const encoded = rest
      .split("/")
      .filter(Boolean)
      .map((part) => encodeURIComponent(part))
      .join("/");
    return `/api/artifacts/view/${encoded}`;
  } catch {
    return href;
  }
}

function resolveOpenHref(href: string | undefined): string | undefined {
  return resolveArtifactViewerHref(resolveVaultNoteHref(href));
}


const ARTIFACT_IMAGE_EXT = String.raw`png|jpe?g|gif|webp`;

/**
 * CloudFront View URLs (`/{user}/artifacts/file.png`) and local `artifacts/file.png`
 * are not loadable in chat <img>. Rewrite them to the session-authenticated media API.
 * Presigned S3 GET links are left as-is.
 */
function resolveArtifactImageSrc(src: string | undefined): string | undefined {
  if (!src) return src;
  try {
    const url = new URL(src, window.location.origin);
    if (
      url.searchParams.has("X-Amz-Algorithm") ||
      url.searchParams.has("X-Amz-Signature")
    ) {
      return src;
    }
    const path = decodeURIComponent(url.pathname || "");
    const userArtifact = new RegExp(
      `^/[^/]+/artifacts/(.+\\.(?:${ARTIFACT_IMAGE_EXT}))$`,
      "i",
    );
    const flatArtifact = new RegExp(
      `^/artifacts/(.+\\.(?:${ARTIFACT_IMAGE_EXT}))$`,
      "i",
    );
    const match = path.match(userArtifact) || path.match(flatArtifact);
    if (!match) return src;
    const rest = match[1];
    if (!rest || rest.includes("..")) return src;
    const encoded = rest
      .split("/")
      .filter(Boolean)
      .map((part) => encodeURIComponent(part))
      .join("/");
    return `/api/artifacts/media/${encoded}`;
  } catch {
    return src;
  }
}


/** Map an attachment ref to a browser-openable URL (new tab), if possible. */
function resolveAttachmentOpenUrl(ref: string): string | null {
  const trimmed = (ref || "").trim();
  if (!trimmed) return null;

  const name = fileNameFromRef(trimmed);
  if (!name) return null;

  // Vault CF traps → vault viewer; artifact text → authenticated artifact viewer.
  const openHref = resolveOpenHref(trimmed);
  if (openHref && openHref !== trimmed) return openHref;

  if (/^https?:\/\//i.test(trimmed)) return trimmed;
  if (trimmed.startsWith("/api/")) return trimmed;

  // Load-files workspace paths → authenticated viewer API.
  return `/api/files/view/${encodeURIComponent(name)}`;
}

function splitAttachmentRefs(refs: string[]): {
  imageUrls: string[];
  filePaths: string[];
} {
  const imageUrls: string[] = [];
  const filePaths: string[] = [];
  for (const ref of refs) {
    if (isHttpImageRef(ref)) imageUrls.push(ref);
    else filePaths.push(ref);
  }
  return { imageUrls, filePaths };
}

function AttachmentMedia({ refs }: { refs: string[] }) {
  const { imageUrls, filePaths } = splitAttachmentRefs(refs);
  if (imageUrls.length === 0 && filePaths.length === 0) return null;
  return (
    <>
      {filePaths.length > 0 && (
        <div className="message-loaded-files" aria-label="첨부 파일">
          {filePaths.map((path) => {
            const openUrl = resolveAttachmentOpenUrl(path);
            const label = fileNameFromRef(path);
            if (openUrl) {
              return (
                <a
                  key={path}
                  className="message-loaded-file message-loaded-file-link"
                  href={openUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  <span className="message-loaded-file-name">{label}</span>
                  <span className="message-loaded-file-tip" role="tooltip">
                    {label}
                    <span className="message-loaded-file-tip-hint">
                      클릭하여 새 탭에서 열기
                    </span>
                  </span>
                </a>
              );
            }
            return (
              <div key={path} className="message-loaded-file">
                <span className="message-loaded-file-name">{label}</span>
                <span className="message-loaded-file-tip" role="tooltip">
                  {label}
                </span>
              </div>
            );
          })}
        </div>
      )}
      {imageUrls.length > 0 && (
        <div className="message-images">
          {imageUrls.map((url) => (
            <img key={url} src={url} alt="" />
          ))}
        </div>
      )}
    </>
  );
}

function isStreamingPrefixOfFinal(partial: string, finalText: string): boolean {
  if (!partial || !finalText) return false;
  if (finalText.startsWith(partial) || partial.startsWith(finalText)) return true;
  const headLen = Math.min(partial.length, finalText.length, 80);
  return partial.slice(0, headLen) === finalText.slice(0, headLen);
}

function filterSupersededTextEvents(events: ToolEvent[], content: string): ToolEvent[] {
  const normalizedContent = normalizeText(content);
  const textIndexes = events
    .map((event, index) => (event.type === "text" ? index : -1))
    .filter((index) => index >= 0);
  const hidden = new Set<number>();

  for (let i = 0; i < textIndexes.length; i += 1) {
    const index = textIndexes[i];
    const text = normalizeText(events[index].data ?? "");
    for (let j = i + 1; j < textIndexes.length; j += 1) {
      const laterIndex = textIndexes[j];
      const later = normalizeText(events[laterIndex].data ?? "");
      if (isStreamingPrefixOfFinal(text, later) && text.length < later.length) {
        hidden.add(index);
        break;
      }
    }
    if (
      !hidden.has(index) &&
      normalizedContent &&
      isStreamingPrefixOfFinal(text, normalizedContent) &&
      text.length < normalizedContent.length
    ) {
      hidden.add(index);
    }
  }

  return events.filter((_, index) => !hidden.has(index));
}

function MarkdownText({ content }: { content: string }) {
  return (
    <ReactMarkdown
      // 6F~12F, 2~2.5처럼 범위에 쓰는 단일 ~ 는 그대로 둔다.
      // 취소선은 ~~텍스트~~ 만 적용한다.
      remarkPlugins={[[remarkGfm, { singleTilde: false }]]}
      components={{
        a: ({ href, children, ...props }) => {
          const openHref = resolveOpenHref(href);
          return (
            <a href={openHref} target="_blank" rel="noopener noreferrer" {...props}>
              {children}
            </a>
          );
        },
        img: ({ src, alt }) => {
          const openSrc = resolveArtifactImageSrc(src);
          return <img src={openSrc} alt={alt ?? ""} />;
        },
        table: ({ children, ...props }) => (
          <div className="md-table-wrap">
            <table {...props}>{children}</table>
          </div>
        ),
        // Avoid <pre><div class="mermaid-block"> — unwrap when Mermaid owns the fence.
        pre: ({ children }) => {
          const nodes = Children.toArray(children);
          const block = nodes.find(
            (node) => isValidElement(node) && node.type === MermaidBlock,
          );
          if (block) return block;
          return <pre>{children}</pre>;
        },
        code: ({ className, children, ...props }) => {
          const match = /language-(\w+)/.exec(className || "");
          const text = String(children).replace(/\n$/, "");
          // Fenced ```mermaid blocks only (not inline `code`).
          if (match?.[1] === "mermaid") {
            return <MermaidBlock code={text} />;
          }
          return (
            <code className={className} {...props}>
              {children}
            </code>
          );
        },
      }}
    >
      {content}
    </ReactMarkdown>
  );
}

async function copyTextToClipboard(text: string): Promise<void> {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return;
    } catch {
      // Fall through when the Clipboard API is blocked or the document is unfocused.
    }
  }

  // Fallback for older browsers / non-secure contexts
  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.setAttribute("readonly", "");
  textarea.style.position = "fixed";
  textarea.style.left = "-9999px";
  document.body.appendChild(textarea);
  textarea.select();
  const copied = document.execCommand("copy");
  document.body.removeChild(textarea);
  if (!copied) {
    throw new Error("Copy failed");
  }
}

const SVG_COPY_STYLE_PROPS = [
  "fill",
  "stroke",
  "stroke-width",
  "stroke-dasharray",
  "stroke-opacity",
  "stroke-linecap",
  "stroke-linejoin",
  "fill-opacity",
  "opacity",
  "font-family",
  "font-size",
  "font-weight",
  "font-style",
  "color",
  "stop-color",
  "stop-opacity",
  "marker-end",
  "marker-start",
  "marker-mid",
  "display",
  "visibility",
] as const;

function svgExportSize(svg: SVGSVGElement): { width: number; height: number } {
  const vb = svg.viewBox?.baseVal;
  if (vb && vb.width > 0 && vb.height > 0) {
    return { width: Math.ceil(vb.width), height: Math.ceil(vb.height) };
  }
  const box = svg.getBoundingClientRect();
  return {
    width: Math.max(1, Math.ceil(box.width || svg.clientWidth || 1)),
    height: Math.max(1, Math.ceil(box.height || svg.clientHeight || 1)),
  };
}

/** Clone SVG with page CSS baked in — bare SVG as <img> drops CSS variables. */
function cloneSvgForExport(svg: SVGSVGElement): SVGSVGElement {
  const clone = svg.cloneNode(true) as SVGSVGElement;
  clone.setAttribute("xmlns", "http://www.w3.org/2000/svg");
  clone.setAttribute("xmlns:xlink", "http://www.w3.org/1999/xlink");

  const { width, height } = svgExportSize(svg);
  clone.setAttribute("width", String(width));
  clone.setAttribute("height", String(height));
  if (!clone.getAttribute("viewBox")) {
    clone.setAttribute("viewBox", `0 0 ${width} ${height}`);
  }

  const srcNodes = [svg, ...Array.from(svg.querySelectorAll("*"))];
  const dstNodes = [clone, ...Array.from(clone.querySelectorAll("*"))];
  for (let i = 0; i < srcNodes.length; i += 1) {
    const src = srcNodes[i];
    const dst = dstNodes[i];
    if (!(src instanceof Element) || !(dst instanceof Element)) continue;
    const cs = getComputedStyle(src);
    for (const prop of SVG_COPY_STYLE_PROPS) {
      const value = cs.getPropertyValue(prop).trim();
      if (!value || value === "none" || value === "normal") continue;
      (dst as SVGElement).style.setProperty(prop, value);
    }
  }

  const bg = document.createElementNS("http://www.w3.org/2000/svg", "rect");
  bg.setAttribute("x", "0");
  bg.setAttribute("y", "0");
  bg.setAttribute("width", "100%");
  bg.setAttribute("height", "100%");
  bg.setAttribute("fill", "#ffffff");
  clone.insertBefore(bg, clone.firstChild);
  return clone;
}

/** Rasterize a Mermaid SVG and put a PNG on the clipboard. */
async function copySvgAsPng(svg: SVGSVGElement): Promise<void> {
  if (!navigator.clipboard?.write) {
    throw new Error("Clipboard image write is not available");
  }
  const { width, height } = svgExportSize(svg);
  const clone = cloneSvgForExport(svg);
  const xml = new XMLSerializer().serializeToString(clone);
  const dataUrl = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(xml)}`;
  const image = new Image();
  image.decoding = "sync";
  await new Promise<void>((resolve, reject) => {
    image.onload = () => resolve();
    image.onerror = () => reject(new Error("Failed to load SVG for copy"));
    image.src = dataUrl;
  });

  const scale = Math.min(3, Math.max(2, window.devicePixelRatio || 2));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(width * scale));
  canvas.height = Math.max(1, Math.round(height * scale));
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("canvas");
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.setTransform(scale, 0, 0, scale, 0, 0);
  ctx.drawImage(image, 0, 0, width, height);

  const png = await new Promise<Blob>((resolve, reject) => {
    canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error("png"))), "image/png");
  });
  await navigator.clipboard.write([new ClipboardItem({ "image/png": png })]);
}

const COPY_ICON = (
  <svg viewBox="0 0 16 16" aria-hidden="true">
    <path
      fill="currentColor"
      d="M5 2a2 2 0 0 0-2 2v7h1.5V4a.5.5 0 0 1 .5-.5h6V2H5Zm3 3a2 2 0 0 0-2 2v6a2 2 0 0 0 2 2h5a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2H8Zm0 1.5h5a.5.5 0 0 1 .5.5v6a.5.5 0 0 1-.5.5H8a.5.5 0 0 1-.5-.5V7a.5.5 0 0 1 .5-.5Z"
    />
  </svg>
);

function isSameLocalDay(a: Date, b: Date): boolean {
  return (
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate()
  );
}

function formatMessageTime(value: string | undefined): { label: string; dateTime: string } | null {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  const now = new Date();
  const time = date.toLocaleTimeString("ko-KR", {
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
  });
  if (isSameLocalDay(date, now)) {
    return { dateTime: date.toISOString(), label: time };
  }
  const sameYear = date.getFullYear() === now.getFullYear();
  const day = date.toLocaleDateString("ko-KR", {
    month: "long",
    day: "numeric",
    ...(sameYear ? {} : { year: "numeric" }),
  });
  return { dateTime: date.toISOString(), label: `${day} ${time}` };
}

/** Collect the visible assistant text, matching what the timeline actually renders. */
function collectAssistantCopyText(content: string, toolEvents: ToolEvent[]): string {
  const visibleEvents = filterSupersededTextEvents(toolEvents, content);
  const parts: string[] = [];
  for (const event of visibleEvents) {
    if (event.type === "text" && (event.data ?? "").trim()) {
      parts.push((event.data ?? "").trim());
    }
  }
  const normalizedContent = normalizeText(content);
  const covered = visibleEvents.some(
    (event) => event.type === "text" && normalizeText(event.data ?? "") === normalizedContent,
  );
  if (normalizedContent && !covered) {
    parts.push(content.trim());
  }
  if (parts.length === 0) return content.trim();
  return parts.join("\n\n");
}

function MessageActions({
  copyText,
  createdAt,
}: {
  copyText: string;
  createdAt?: string;
}) {
  const [copied, setCopied] = useState(false);
  const copiedTimerRef = useRef<number | null>(null);
  const time = formatMessageTime(createdAt);

  useEffect(() => {
    return () => {
      if (copiedTimerRef.current != null) {
        window.clearTimeout(copiedTimerRef.current);
      }
    };
  }, []);

  async function handleCopy() {
    if (!copyText) return;
    try {
      await copyTextToClipboard(copyText);
      setCopied(true);
      if (copiedTimerRef.current != null) {
        window.clearTimeout(copiedTimerRef.current);
      }
      copiedTimerRef.current = window.setTimeout(() => {
        setCopied(false);
        copiedTimerRef.current = null;
      }, 1500);
    } catch (err) {
      console.error("Copy failed", err);
    }
  }

  if (!copyText && !time) return null;

  return (
    <div className={`message-actions${copied ? " is-copied" : ""}`}>
      {copyText ? (
        <button
          type="button"
          className="message-copy-btn"
          onClick={() => void handleCopy()}
          aria-label={copied ? "복사됨" : "복사"}
          title={copied ? "복사됨" : "복사"}
        >
          {COPY_ICON}
          <span>{copied ? "복사됨" : "복사"}</span>
        </button>
      ) : null}
      {time ? (
        <time className="message-time" dateTime={time.dateTime}>
          {time.label}
        </time>
      ) : null}
    </div>
  );
}

function getSelectedTextInElement(element: HTMLElement): string {
  const selection = window.getSelection();
  if (!selection || selection.isCollapsed || selection.rangeCount === 0) {
    return "";
  }

  const range = selection.getRangeAt(0);
  if (
    !element.contains(range.commonAncestorContainer) &&
    range.commonAncestorContainer !== element
  ) {
    return "";
  }

  return selection.toString();
}

function MarkdownContextMenu({
  menu,
  onClose,
}: {
  menu: ContextMenuState;
  onClose: () => void;
}) {
  const menuRef = useRef<HTMLDivElement>(null);
  const hasSelection = menu.selectedText.length > 0;

  useEffect(() => {
    function onDocMouseDown(e: globalThis.MouseEvent) {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        onClose();
      }
    }
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") onClose();
    }
    function onScroll() {
      onClose();
    }
    document.addEventListener("mousedown", onDocMouseDown);
    document.addEventListener("keydown", onKeyDown);
    window.addEventListener("scroll", onScroll, true);
    return () => {
      document.removeEventListener("mousedown", onDocMouseDown);
      document.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("scroll", onScroll, true);
    };
  }, [onClose]);

  useEffect(() => {
    const el = menuRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const pad = 8;
    let left = menu.x;
    let top = menu.y;
    if (left + rect.width > window.innerWidth - pad) {
      left = Math.max(pad, window.innerWidth - rect.width - pad);
    }
    if (top + rect.height > window.innerHeight - pad) {
      top = Math.max(pad, window.innerHeight - rect.height - pad);
    }
    el.style.left = `${left}px`;
    el.style.top = `${top}px`;
  }, [menu.x, menu.y]);

  function handleCopy(text: string) {
    void copyTextToClipboard(text);
    onClose();
  }

  function handleCopyImage() {
    const svg = menu.diagramSvg;
    if (!svg) return;
    void copySvgAsPng(svg)
      .catch((err) => {
        console.error("Copy image failed", err);
        window.alert("이미지 복사에 실패했습니다. 브라우저가 클립보드 이미지 쓰기를 지원하는지 확인해 주세요.");
      })
      .finally(onClose);
  }

  return (
    <div
      ref={menuRef}
      className="message-context-menu"
      role="menu"
      style={{ left: menu.x, top: menu.y }}
    >
      {menu.diagramSvg ? (
        <button type="button" role="menuitem" onClick={handleCopyImage}>
          {COPY_ICON}
          Copy image
        </button>
      ) : null}
      {hasSelection ? (
        <button type="button" role="menuitem" onClick={() => handleCopy(menu.selectedText)}>
          {COPY_ICON}
          Copy
        </button>
      ) : (
        <button type="button" role="menuitem" onClick={() => handleCopy(menu.markdown)}>
          {COPY_ICON}
          Copy markdown contents
        </button>
      )}
    </div>
  );
}

function MarkdownBubble({ content }: { content: string }) {
  const [menu, setMenu] = useState<ContextMenuState | null>(null);
  const bubbleRef = useRef<HTMLDivElement>(null);

  function onContextMenu(e: MouseEvent<HTMLDivElement>) {
    if (!content.trim()) return;
    // Let the browser show its native menus for links / images
    // (Open in New Tab, Save Image As…, etc.)
    const target = e.target as HTMLElement | null;
    if (target?.closest("a[href], img")) return;
    e.preventDefault();
    const selectedText = bubbleRef.current
      ? getSelectedTextInElement(bubbleRef.current)
      : "";
    const diagram = target?.closest(".mermaid-block")?.querySelector("svg");
    setMenu({
      x: e.clientX,
      y: e.clientY,
      markdown: content,
      selectedText,
      diagramSvg: diagram instanceof SVGSVGElement ? diagram : null,
    });
  }

  return (
    <>
      <div ref={bubbleRef} className="message-bubble" onContextMenu={onContextMenu}>
        <MarkdownText content={content} />
      </div>
      {menu && <MarkdownContextMenu menu={menu} onClose={() => setMenu(null)} />}
    </>
  );
}

/** Render events in order; consecutive tool/info events collapse into one ToolTimeline. */
function renderTimelineEvents(
  events: ToolEvent[],
  role: "user" | "assistant",
  live: boolean,
) {
  const out: ReactNode[] = [];
  let group: ToolEvent[] = [];
  const flush = (at: number) => {
    if (group.length === 0) return;
    out.push(<ToolTimeline key={`tools-${at}`} events={group} live={live} />);
    group = [];
  };
  events.forEach((event, index) => {
    if (event.type === "text") {
      flush(index);
      out.push(
        role === "assistant" ? (
          <MarkdownBubble key={`text-${index}`} content={event.data ?? ""} />
        ) : (
          <div key={`text-${index}`} className="message-bubble">
            {event.data}
          </div>
        ),
      );
    } else {
      group.push(event);
    }
  });
  flush(events.length);
  return out;
}

/** Persisted per-run token breakdown (latest "context" event), if any. */
function extractContext(events: ToolEvent[]): {
  rest: ToolEvent[];
  context?: ContextBreakdown;
} {
  const ctxEvent = [...events].reverse().find((e) => e.type === "context");
  if (!ctxEvent) return { rest: events };
  const raw = ctxEvent.data as unknown;
  const context =
    raw && typeof raw === "object" ? (raw as ContextBreakdown) : undefined;
  return { rest: events.filter((e) => e.type !== "context"), context };
}

function MessageContext({
  context: persisted,
  compactTaskId,
}: {
  context: ContextBreakdown;
  compactTaskId?: string;
}) {
  // Breakdown recomputed by Compact; shown in both the summary line and the bar.
  const [compacted, setCompacted] = useState<ContextBreakdown | null>(null);
  const context = compacted ?? persisted;
  return (
    <div className="message-context-row">
      <details className="message-context">
        <summary>
          컨텍스트 구성 = {context.total.toLocaleString()} tokens
          {context.context_window
            ? ` (${((context.total / context.context_window) * 100).toFixed(1)}% of ${fmt(context.context_window)})`
            : ""}
        </summary>
        <ContextBar
          context={context}
          compactTaskId={compactTaskId}
          onContextChange={setCompacted}
        />
      </details>
    </div>
  );
}

export function MessageBubble(props: Props) {
  const { rest, context } = extractContext(props.toolEvents ?? []);
  const bubble = <MessageBubbleBody {...props} toolEvents={rest} />;
  if (!props.showContext || !context || props.role !== "assistant" || props.live) return bubble;
  return (
    <>
      {bubble}
      <MessageContext context={context} compactTaskId={props.compactTaskId} />
    </>
  );
}

function MessageBubbleBody({
  role,
  content,
  images = [],
  toolEvents = [],
  live = false,
  createdAt,
  inProgress = false,
}: Props) {
  const visibleEvents = filterSupersededTextEvents(toolEvents, content);
  const hasTimelineText = visibleEvents.some((event) => event.type === "text");
  const normalizedContent = normalizeText(content);
  const contentCoveredByTimeline = visibleEvents.some(
    (event) => event.type === "text" && normalizeText(event.data ?? "") === normalizedContent,
  );
  const showTrailingContent = normalizedContent.length > 0 && !contentCoveredByTimeline;
  const assistantActions =
    role === "assistant" && !live && !inProgress ? (
      <MessageActions
        copyText={collectAssistantCopyText(content, toolEvents)}
        createdAt={createdAt}
      />
    ) : null;

  if (hasTimelineText) {
    return (
      <div className={`message-row ${role}`}>
        <div className="message-timeline">
          {renderTimelineEvents(visibleEvents, role, live)}
        </div>
        {showTrailingContent &&
          (role === "assistant" ? (
            <MarkdownBubble content={content} />
          ) : (
            <div className="message-bubble">{content}</div>
          ))}
        {images.length > 0 && <AttachmentMedia refs={images} />}
        {assistantActions}
      </div>
    );
  }

  return (
    <div className={`message-row ${role}`}>
      {toolEvents.length > 0 && (
        <div className="tool-events">
          <ToolTimeline events={toolEvents} live={live} />
        </div>
      )}
      {role === "user" && images.length > 0 && <AttachmentMedia refs={images} />}
      {content.trim() &&
        (role === "assistant" ? (
          <MarkdownBubble content={content} />
        ) : (
          <div className="message-bubble">{content}</div>
        ))}
      {role !== "user" && images.length > 0 && <AttachmentMedia refs={images} />}
      {assistantActions}
    </div>
  );
}

export function MessageFromRecord({
  message,
  showContext,
  compactTaskId,
}: {
  message: Message;
  showContext?: boolean;
  compactTaskId?: string;
}) {
  return (
    <MessageBubble
      showContext={showContext}
      compactTaskId={compactTaskId}
      role={message.role}
      content={message.content}
      images={message.images}
      toolEvents={message.tool_events}
      createdAt={message.created_at}
      inProgress={message.status === "streaming"}
    />
  );
}
