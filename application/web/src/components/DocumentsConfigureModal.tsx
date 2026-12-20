import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { api } from "../api";

interface Props {
  onClose: () => void;
  onFileUploaded?: () => void;
}

export function DocumentsConfigureModal({ onClose, onFileUploaded }: Props) {
  const [pendingFiles, setPendingFiles] = useState<File[]>([]);
  const [uploadProgress, setUploadProgress] = useState<{
    current: number;
    total: number;
    name: string;
  } | null>(null);
  const [foundationModelParser, setFoundationModelParser] = useState(true);
  const [parallelProcessing, setParallelProcessing] = useState(true);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      setLoading(true);
      setError(null);
      try {
        const data = await api.getDocumentsConfig();
        if (cancelled) return;
        setFoundationModelParser(
          data.foundation_model_parser_enabled !== false,
        );
        setParallelProcessing(data.parallel_processing_enabled !== false);
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : String(err));
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape" && !busy) onClose();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [busy, onClose]);

  async function uploadDocs(files: File[]) {
    await api.putDocumentsConfig({
      foundation_model_parser_enabled: foundationModelParser,
      parallel_processing_enabled: parallelProcessing,
    });
    for (let i = 0; i < files.length; i++) {
      const file = files[i];
      setUploadProgress({
        current: i + 1,
        total: files.length,
        name: file.name,
      });
      // Upload only — parent opens Documents Sync and starts extraction.
      await api.uploadDocumentsFile(file, { parse: false });
    }
  }

  async function handleSave() {
    setBusy(true);
    setError(null);
    try {
      await api.putDocumentsConfig({
        foundation_model_parser_enabled: foundationModelParser,
        parallel_processing_enabled: parallelProcessing,
      });

      if (pendingFiles.length > 0) {
        await uploadDocs(pendingFiles);
        setPendingFiles([]);
        setUploadProgress(null);
        if (fileInputRef.current) fileInputRef.current.value = "";
        onClose();
        onFileUploaded?.();
        return;
      }

      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handlePickFile(fileList: FileList | null) {
    if (!fileList || fileList.length === 0) return;
    const files = Array.from(fileList);
    if (fileInputRef.current) fileInputRef.current.value = "";

    setPendingFiles(files);
    setError(null);
    setBusy(true);
    try {
      await uploadDocs(files);
      setPendingFiles([]);
      setUploadProgress(null);
      onClose();
      onFileUploaded?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
      setUploadProgress(null);
    }
  }

  function primaryButtonLabel(): string {
    if (!busy) return "저장";
    if (uploadProgress) {
      return `업로드 중 (${uploadProgress.current}/${uploadProgress.total})…`;
    }
    return "저장 중…";
  }

  return createPortal(
    <div
      className="modal-overlay documents-configure-overlay"
      role="dialog"
      aria-modal="true"
      aria-labelledby="documents-configure-title"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !busy) onClose();
      }}
    >
      <div className="modal documents-configure-modal">
        <h2 id="documents-configure-title">Documents 등록</h2>
        {loading ? (
          <p className="documents-configure-muted">불러오는 중…</p>
        ) : (
          <>
            <label className="documents-configure-toggle">
              <span className="documents-configure-toggle-title">
                Foundation Model Parser
              </span>
              <input
                type="checkbox"
                checked={foundationModelParser}
                disabled={busy}
                onChange={(e) => setFoundationModelParser(e.target.checked)}
              />
            </label>

            <label className="documents-configure-toggle">
              <span className="documents-configure-toggle-title">
                Parallel Processing
              </span>
              <input
                type="checkbox"
                checked={parallelProcessing}
                disabled={busy}
                onChange={(e) => setParallelProcessing(e.target.checked)}
              />
            </label>

            <div className="documents-configure-doc-section">
              <div className="documents-configure-section-label">
                문서 추가
              </div>
              <div className="documents-configure-docs">
                <input
                  ref={fileInputRef}
                  type="file"
                  multiple
                  className="documents-configure-file-input"
                  accept=".pdf,.md,.txt,.markdown,.rst,.docx,.pptx,.csv,.json,.html,.htm,application/pdf,text/plain,text/markdown"
                  disabled={busy}
                  onChange={(e) => {
                    void handlePickFile(e.target.files);
                  }}
                />
                <div className="documents-configure-docs-actions">
                  <button
                    type="button"
                    className="modal-btn-secondary"
                    disabled={busy}
                    onClick={() => fileInputRef.current?.click()}
                  >
                    파일 선택…
                  </button>
                </div>
                {pendingFiles.length > 0 ? (
                  <ul className="documents-configure-docs-list">
                    {pendingFiles.map((file) => (
                      <li key={`${file.name}-${file.size}-${file.lastModified}`}>
                        <span className="documents-configure-docs-name">
                          {file.name}
                        </span>
                        <span className="documents-configure-docs-meta">
                          {(file.size / 1024).toFixed(1)} KB
                        </span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="documents-configure-docs-empty">
                    파일을 선택하면 업로드 후 Foundation Model로 병렬 파싱합니다.
                    (Ctrl/Cmd 또는 Shift로 여러 파일 선택 가능)
                  </p>
                )}
              </div>
            </div>
          </>
        )}
        {error ? (
          <p className="modal-error" role="alert">
            {error}
          </p>
        ) : null}
        <div className="modal-actions">
          <button
            type="button"
            className="modal-btn-secondary"
            disabled={busy}
            onClick={onClose}
          >
            닫기
          </button>
          <button
            type="button"
            className="send-btn"
            disabled={busy || loading}
            onClick={() => void handleSave()}
          >
            {primaryButtonLabel()}
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
}
