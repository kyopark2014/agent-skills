import { useCallback, useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { api, type DocumentsDocument } from "../api";
import { copyDocumentForChat } from "../pendingLoadFile";
import { DocumentsConfigureModal } from "./DocumentsConfigureModal";
import {
  SyncProgressModal,
  type SyncProgressInfo,
} from "./SyncProgressModal";

interface Props {
  onClose: () => void;
}

function formatBytes(bytes: number | undefined): string {
  if (bytes == null || !Number.isFinite(bytes) || bytes < 0) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatCreatedAt(value: string | undefined): string | null {
  const raw = (value || "").trim();
  if (!raw) return null;
  const date = new Date(raw);
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleString("ko-KR", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function documentSublineParts(
  doc: DocumentsDocument,
  extra: Array<string | null | undefined> = [],
): string {
  const timestamp =
    doc.status === "extracted"
      ? formatCreatedAt(doc.extracted_at) || formatCreatedAt(doc.created_at)
      : formatCreatedAt(doc.created_at);
  const parts = [timestamp, ...extra, formatBytes(doc.bytes)].filter(Boolean);
  return parts.length > 0 ? parts.join(" · ") : "—";
}

function openInNewTab(url: string) {
  window.open(url, "_blank", "noopener,noreferrer");
}

function documentKey(doc: DocumentsDocument): string {
  return doc.filename || doc.md_file || doc.display_name || "doc";
}

export function DocumentsListModal({ onClose }: Props) {
  const [documents, setDocuments] = useState<DocumentsDocument[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [deletingKey, setDeletingKey] = useState<string | null>(null);
  const [configureOpen, setConfigureOpen] = useState(false);
  const [syncPopupOpen, setSyncPopupOpen] = useState(false);
  const [syncBusy, setSyncBusy] = useState(false);
  const [syncFailed, setSyncFailed] = useState(false);
  const [syncMessage, setSyncMessage] = useState<string | null>(null);
  const [syncProgress, setSyncProgress] = useState<SyncProgressInfo | null>(
    null,
  );

  const loadList = useCallback(async () => {
    setError(null);
    try {
      const data = await api.getDocumentsList();
      setDocuments(data.documents ?? []);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadList();
  }, [loadList]);

  useEffect(() => {
    if (!syncBusy && !syncPopupOpen) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;

    async function pollDocumentsSync() {
      try {
        const next = await api.getDocumentsStatus();
        if (cancelled) return;
        const busy = next.status === "queued" || next.status === "running";
        setSyncBusy(busy);
        setSyncFailed(next.status === "error");
        if (next.progress) {
          setSyncProgress(next.progress);
        }
        if (busy) {
          setSyncMessage(
            next.message || "Documents 동기화를 백그라운드에서 실행 중입니다.",
          );
          timer = setTimeout(pollDocumentsSync, 1500);
          return;
        }
        // Always refresh the document list when sync leaves the busy state
        // (ready / unchanged / error / idle after restart).
        void loadList();
        if (next.status === "ready") {
          setSyncMessage(
            next.message || "Documents 동기화가 완료되었습니다.",
          );
        } else if (next.status === "unchanged") {
          setSyncMessage(
            next.message ||
              "No files changed since last run. Nothing to update.",
          );
        } else if (next.status === "error") {
          setSyncMessage(next.error || "Documents 동기화에 실패했습니다.");
        } else if (next.message) {
          setSyncMessage(next.message);
        }
      } catch {
        if (cancelled) return;
        if (syncBusy) {
          timer = setTimeout(pollDocumentsSync, 4000);
        }
      }
    }

    void pollDocumentsSync();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [syncBusy, syncPopupOpen, loadList]);

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if (
        e.key === "Escape" &&
        !configureOpen &&
        !syncPopupOpen
      )
        onClose();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose, configureOpen, syncPopupOpen]);

  async function startDocumentsSync() {
    setSyncPopupOpen(true);
    setSyncBusy(true);
    setSyncFailed(false);
    setSyncProgress(null);
    setSyncMessage("Documents 동기화를 시작합니다…");
    try {
      const next = await api.syncDocuments();
      const busy = next.status === "queued" || next.status === "running";
      setSyncBusy(busy);
      setSyncFailed(next.status === "error");
      if (next.progress) setSyncProgress(next.progress);
      if (next.status === "unchanged") {
        setSyncMessage(
          next.message ||
            "No files changed since last run. Nothing to update.",
        );
      } else if (next.status === "ready") {
        setSyncMessage(next.message || "Documents 동기화가 완료되었습니다.");
      } else if (next.status === "error") {
        setSyncMessage(next.error || "Documents 동기화에 실패했습니다.");
      } else {
        setSyncMessage(
          next.message || "Documents 동기화를 백그라운드에서 실행 중입니다.",
        );
      }
    } catch (err) {
      setSyncBusy(false);
      setSyncFailed(true);
      setSyncMessage(err instanceof Error ? err.message : String(err));
    }
  }

  function openMarkdown(doc: DocumentsDocument) {
    const url = doc.md_viewer_url;
    if (!url) return;
    openInNewTab(url);
  }

  function openPdf(doc: DocumentsDocument) {
    const url = doc.pdf_api_url || doc.pdf_url;
    if (!url) return;
    openInNewTab(url);
  }

  async function copyMarkdownPath(doc: DocumentsDocument) {
    const path =
      (doc.md_workspace_path || "").trim() ||
      (doc.md_path || "").trim() ||
      (doc.md_url || "").trim();
    if (!path) return;
    const name =
      (doc.md_file || "").trim() ||
      path.split("/").pop() ||
      doc.filename ||
      "document.md";
    const mdBytes = Number(doc.md_bytes);
    const viewUrl = (doc.md_viewer_url || "").trim();
    // Attach chip in chat + stage path; prefer local markdown path for the agent.
    copyDocumentForChat({
      path,
      name,
      size: Number.isFinite(mdBytes) && mdBytes > 0 ? mdBytes : 0,
      ...(viewUrl ? { viewUrl } : {}),
    });
    try {
      await navigator.clipboard.writeText(path);
    } catch {
      // Clipboard is optional; chat attachment still works via event.
    }
    onClose();
  }

  async function deleteDocument(doc: DocumentsDocument) {
    const filename = (doc.filename || "").trim();
    if (!filename) {
      setError("삭제할 파일명이 없습니다.");
      return;
    }
    const label =
      doc.display_name ||
      doc.title ||
      doc.original_filename ||
      filename;
    const confirmed = window.confirm(
      `"${label}" 문서와 관련 파일(원본·JSON·Markdown)을 삭제할까요?\n이 작업은 되돌릴 수 없습니다.`,
    );
    if (!confirmed) return;

    const key = documentKey(doc);
    setDeletingKey(key);
    setError(null);
    try {
      await api.deleteDocumentsDocument(filename);
      setDocuments((prev) =>
        prev.filter((d) => (d.filename || "").trim() !== filename),
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setDeletingKey(null);
    }
  }

  return createPortal(
    <>
      <div
        className="modal-overlay"
        role="dialog"
        aria-modal="true"
        aria-labelledby="documents-doc-list-title"
        onMouseDown={(e) => {
          if (
            e.target === e.currentTarget &&
            !configureOpen &&
            !syncPopupOpen
          )
            onClose();
        }}
      >
        <div className="modal documents-doc-list-modal">
          <div className="documents-doc-list-header">
            <h2 id="documents-doc-list-title">Documents</h2>
            <div className="documents-doc-list-header-actions">
              <button
                type="button"
                className="documents-doc-list-register-btn"
                onClick={() => setConfigureOpen(true)}
              >
                등록
              </button>
            </div>
          </div>
          {loading ? (
            <p className="documents-configure-muted">문서 목록을 불러오는 중…</p>
          ) : documents.length === 0 ? (
            error ? (
              <p className="modal-error" role="alert">
                {error}
              </p>
            ) : (
              <p className="documents-configure-docs-empty">
                등록된 문서가 없습니다. 오른쪽 상단 「등록」에서 파일을
                업로드하세요.
              </p>
            )
          ) : (
            <>
              {error ? (
                <p className="modal-error" role="alert">
                  {error}
                </p>
              ) : null}
              <ul className="documents-doc-list">
                {documents.map((doc) => {
                  const key = documentKey(doc);
                  const itemTitle =
                    doc.display_name ||
                    doc.title ||
                    doc.original_filename ||
                    doc.filename ||
                    doc.md_file ||
                    "document";
                  const canDelete = Boolean((doc.filename || "").trim());
                  const isDeleting = deletingKey === key;
                  const canMd = Boolean(doc.md_available && doc.md_viewer_url);
                  const canPdf = Boolean(
                    doc.pdf_available && (doc.pdf_api_url || doc.pdf_url),
                  );
                  const canCopy = Boolean(
                    doc.md_workspace_path || doc.md_url || doc.md_path,
                  );
                  return (
                    <li key={key} className="documents-doc-list-item">
                      <div className="documents-doc-list-meta">
                        <span
                          className="documents-doc-list-name"
                          title={itemTitle}
                        >
                          {itemTitle}
                        </span>
                        <span className="documents-doc-list-sub">
                          {documentSublineParts(doc, [doc.status || "—"])}
                        </span>
                      </div>
                      <div className="documents-doc-list-actions">
                        <button
                          type="button"
                          className="documents-doc-list-btn"
                          disabled={!canMd || isDeleting}
                          title={
                            canMd
                              ? "Markdown viewer (새 탭)"
                              : "Markdown 없음 (파싱 대기)"
                          }
                          onClick={() => openMarkdown(doc)}
                        >
                          Markdown
                        </button>
                        <button
                          type="button"
                          className="documents-doc-list-btn"
                          disabled={!canPdf || isDeleting}
                          title={
                            canPdf
                              ? "PDF (새 탭)"
                              : "PDF 파일을 찾을 수 없습니다"
                          }
                          onClick={() => openPdf(doc)}
                        >
                          PDF
                        </button>
                        <button
                          type="button"
                          className="documents-doc-list-btn documents-doc-list-btn-success"
                          disabled={!canCopy || isDeleting}
                          title={
                            canCopy
                              ? "채팅 입력창에 Markdown 첨부 + 경로 복사"
                              : "Markdown 경로 없음 (파싱 후 사용)"
                          }
                          onClick={() => void copyMarkdownPath(doc)}
                        >
                          복사
                        </button>
                        <button
                          type="button"
                          className="documents-doc-list-btn documents-doc-list-btn-danger"
                          disabled={!canDelete || isDeleting}
                          title={
                            canDelete
                              ? "원본·JSON·Markdown 및 목록에서 삭제"
                              : "삭제할 파일명이 없습니다"
                          }
                          onClick={() => void deleteDocument(doc)}
                        >
                          {isDeleting ? "삭제 중…" : "삭제"}
                        </button>
                      </div>
                    </li>
                  );
                })}
              </ul>
            </>
          )}
          <div className="modal-actions">
            <button
              type="button"
              className="modal-btn-secondary"
              onClick={onClose}
            >
              닫기
            </button>
          </div>
        </div>
      </div>
      {configureOpen ? (
        <DocumentsConfigureModal
          onClose={() => setConfigureOpen(false)}
          onFileUploaded={() => {
            setConfigureOpen(false);
            void startDocumentsSync();
          }}
        />
      ) : null}
      {syncPopupOpen ? (
        <SyncProgressModal
          title="Documents Sync"
          busy={syncBusy}
          failed={syncFailed}
          message={syncMessage}
          progress={syncProgress}
          onClose={() => {
            setSyncPopupOpen(false);
            void loadList();
          }}
        />
      ) : null}
    </>,
    document.body,
  );
}
