"""Documents service — list / upload / parse / delete under per-user ``documents/``.

Layout (local + S3)::

    {user}/documents/
      docs/         # originals
      markdown/     # {stem}.md + {stem}.md.metadata.json  (KB data source prefix)
      vault/        # ob-note vault mirror (Note Sync; nested *.md)
      json/         # {stem}.json  (extraction meta)
      document_list.json
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import traceback
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import boto3

from application import utils

logger = logging.getLogger("documents_service")

LIST_NAME = "document_list.json"
DOCS_SUBDIR = "docs"
MARKDOWN_SUBDIR = "markdown"
# Legacy folder name from early Documents implementation.
_LEGACY_MARKDOWN_SUBDIR = "markdowns"
JSON_SUBDIR = "json"

ALLOWED_EXTENSIONS = {
    ".pdf",
    ".md",
    ".txt",
    ".text",
    ".rst",
    ".markdown",
    ".docx",
    ".pptx",
    ".csv",
    ".json",
    ".html",
    ".htm",
}

# Already markdown — register as-is (no PDF/OCR conversion, no YAML wrapper).
_NATIVE_MARKDOWN_EXTS = {".md", ".markdown"}

# Keep Unicode letters/digits (Hangul etc.) and common punctuation; strip
# path separators / control characters. ASCII-only was collapsing Korean
# names like ``삼성….pdf`` to ``upload.pdf``.
_UNSAFE_FILENAME_RE = re.compile(r"[^\w.\- ()\[\]{}+#,&%=~@+]", re.UNICODE)
_MULTI_SEP_RE = re.compile(r"[_.\-]{2,}")
_MAX_BYTES = 80 * 1024 * 1024

_SETTINGS_FMP = "documents_foundation_model_parser_enabled"
_SETTINGS_PARALLEL = "documents_parallel_processing_enabled"

_parse_lock = threading.Lock()
_parse_jobs: dict[str, dict[str, Any]] = {}
_sync_lock = threading.Lock()
_sync_states: dict[str, dict[str, Any]] = {}
_sync_running: set[str] = set()


class DocumentsServiceError(Exception):
    def __init__(self, detail: str, status_code: int = 400):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def _user_key(user_id: str | None) -> str:
    return utils.sanitize_user_path_segment(user_id) or "default"


def _default_sync_state(user_id: str) -> dict[str, Any]:
    return {
        "user_id": user_id,
        "status": "idle",
        "message": None,
        "error": None,
        "last_success_at": None,
        "progress": {
            "file": None,
            "file_i": None,
            "file_n": None,
            "page": None,
            "page_n": None,
            "pct": None,
            "aggregated": False,
        },
    }


def _get_sync_state(user_id: str) -> dict[str, Any]:
    key = _user_key(user_id)
    with _sync_lock:
        state = _sync_states.get(key)
        if state is None:
            state = _default_sync_state(user_id)
            _sync_states[key] = state
        return dict(state)


def _update_sync_state(user_id: str, **updates: Any) -> dict[str, Any]:
    key = _user_key(user_id)
    with _sync_lock:
        state = _sync_states.get(key)
        if state is None:
            state = _default_sync_state(user_id)
            _sync_states[key] = state
        progress = updates.pop("progress", None)
        state.update(updates)
        if progress is not None and isinstance(progress, dict):
            merged = dict(state.get("progress") or {})
            merged.update(progress)
            state["progress"] = merged
        return dict(state)


def get_sync_status(user_id: str) -> dict[str, Any]:
    """Status payload for Documents Sync modal."""
    state = _get_sync_state(user_id)
    cfg = get_documents_config(user_id)
    # Reflect in-flight single-file parse jobs if sync state went idle early.
    key = _user_key(user_id)
    with _parse_lock:
        active = [v for k, v in _parse_jobs.items() if k.startswith(f"{key}:")]
    if active and state.get("status") not in {"queued", "running"}:
        first = active[0]
        state = _update_sync_state(
            user_id,
            status="running",
            message="Documents 동기화를 백그라운드에서 실행 중입니다.",
            progress={
                "file": first.get("filename"),
                "file_i": 1,
                "file_n": len(active),
                "pct": None,
            },
        )
    return {
        **state,
        "foundation_model_parser_enabled": cfg["foundation_model_parser_enabled"],
        "parallel_processing_enabled": cfg["parallel_processing_enabled"],
    }


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _nfc(value: str) -> str:
    return unicodedata.normalize("NFC", value or "")


def sanitize_filename(filename: str, *, default: str = "upload.bin") -> str:
    name = _nfc(os.path.basename(filename or "").strip())
    # Hard-block path separators even if they somehow appear in the basename.
    name = name.replace("/", "_").replace("\\", "_").replace("\0", "")
    if not name:
        return default
    stem, ext = os.path.splitext(name)
    ext = ext.lower() if ext else ""
    stem = _UNSAFE_FILENAME_RE.sub("_", stem).strip(" ._-\t")
    stem = _MULTI_SEP_RE.sub("_", stem)
    stem = re.sub(r"\s+", " ", stem).strip()
    if not stem:
        stem = "upload"
    return f"{stem}{ext}" if ext else stem


def get_user_documents_dir(user_id: str | None) -> str:
    segment = utils.sanitize_user_path_segment(user_id) or "default"
    return os.path.join(utils.SESSION_STORAGE_DIR, segment, "documents")


def ensure_documents_layout(user_id: str | None) -> Path:
    root = Path(get_user_documents_dir(user_id))
    for sub in (DOCS_SUBDIR, MARKDOWN_SUBDIR, JSON_SUBDIR):
        (root / sub).mkdir(parents=True, exist_ok=True)
    return root


def docs_dir(user_id: str | None) -> Path:
    return ensure_documents_layout(user_id) / DOCS_SUBDIR


def markdowns_dir(user_id: str | None) -> Path:
    """Local markdown output dir (``documents/markdown``)."""
    return ensure_documents_layout(user_id) / MARKDOWN_SUBDIR


def json_dir(user_id: str | None) -> Path:
    return ensure_documents_layout(user_id) / JSON_SUBDIR


def safe_doc_name(filename: str | None) -> str | None:
    """Return ``filename`` if it is a plain file name, else None.

    Registry contents (document_list.json) live on the shared mount and are
    untrusted: reject separators, NUL, "." / ".." and anything that is not
    already its own basename.
    """
    name = _nfc(filename or "").strip()
    if not name or name in {".", ".."}:
        return None
    if "/" in name or "\\" in name or "\0" in name:
        return None
    if os.path.basename(name) != name:
        return None
    return name


def resolve_doc_source(user_id: str | None, filename: str | None) -> Path | None:
    """Resolve a registry filename to a file strictly inside docs_dir.

    Returns None for unsafe names, symlinks, or paths escaping docs_dir.
    """
    name = safe_doc_name(filename)
    if name is None:
        return None
    root = docs_dir(user_id).resolve()
    candidate = root / name
    if candidate.is_symlink():
        return None
    try:
        resolved = candidate.resolve()
    except (OSError, RuntimeError):
        return None
    if not resolved.is_relative_to(root):
        return None
    return resolved


def _resolve_local_markdown(user_id: str | None, stem: str) -> Path | None:
    primary = markdowns_dir(user_id) / f"{stem}.md"
    if primary.is_file():
        return primary
    legacy = (
        Path(get_user_documents_dir(user_id))
        / _LEGACY_MARKDOWN_SUBDIR
        / f"{stem}.md"
    )
    if legacy.is_file():
        return legacy
    return None


def list_path(user_id: str | None) -> Path:
    return ensure_documents_layout(user_id) / LIST_NAME


def documents_s3_key(user_id: str | None, subdir: str, file_name: str) -> str:
    segment = utils.sanitize_user_path_segment(user_id) or "default"
    safe = sanitize_filename(file_name)
    return f"{segment}/documents/{subdir.strip('/')}/{safe}"


def documents_s3_uri(user_id: str | None, subdir: str, file_name: str) -> str:
    """Full ``s3://bucket/key`` URI for a documents object (KB ``original_url``)."""
    bucket = (utils.ensure_s3_bucket() or "").strip()
    key = documents_s3_key(user_id, subdir, file_name)
    if not bucket:
        return key
    return f"s3://{bucket}/{key}"


def _load_list(user_id: str | None) -> dict[str, Any]:
    path = list_path(user_id)
    if not path.is_file():
        return {"documents": [], "updated_at": None}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {"documents": [], "updated_at": None}
        docs = data.get("documents")
        if not isinstance(docs, list):
            data["documents"] = []
        return data
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Failed to load document list %s: %s", path, exc)
        return {"documents": [], "updated_at": None}


def _save_list(user_id: str | None, data: dict[str, Any]) -> None:
    path = list_path(user_id)
    data["updated_at"] = _now_iso()
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _upsert_entry(user_id: str | None, entry: dict[str, Any]) -> dict[str, Any]:
    data = _load_list(user_id)
    docs = list(data.get("documents") or [])
    key = _nfc(entry.get("filename") or "")
    replaced = False
    for i, prev in enumerate(docs):
        if _nfc(prev.get("filename") or "") == key:
            merged = {**prev, **entry}
            docs[i] = merged
            entry = merged
            replaced = True
            break
    if not replaced:
        docs.append(entry)
    data["documents"] = docs
    _save_list(user_id, data)
    return entry


def _remove_entry(user_id: str | None, filename: str) -> bool:
    data = _load_list(user_id)
    key = _nfc(filename)
    docs = [d for d in (data.get("documents") or []) if _nfc(d.get("filename") or "") != key]
    if len(docs) == len(data.get("documents") or []):
        return False
    data["documents"] = docs
    _save_list(user_id, data)
    return True


def _read_raw_user_settings(user_id: str | None) -> dict[str, Any]:
    return utils.read_raw_user_settings(user_id)


def get_documents_config(user_id: str | None) -> dict[str, Any]:
    settings = _read_raw_user_settings(user_id)
    return {
        "foundation_model_parser_enabled": bool(
            settings.get(_SETTINGS_FMP, True)
        ),
        "parallel_processing_enabled": bool(
            settings.get(_SETTINGS_PARALLEL, True)
        ),
    }


def put_documents_config(
    user_id: str | None,
    *,
    foundation_model_parser_enabled: bool | None = None,
    parallel_processing_enabled: bool | None = None,
) -> dict[str, Any]:
    if not utils.sanitize_user_path_segment(user_id):
        raise DocumentsServiceError("Invalid user_id", 400)
    raw = _read_raw_user_settings(user_id)
    if foundation_model_parser_enabled is not None:
        raw[_SETTINGS_FMP] = bool(foundation_model_parser_enabled)
    if parallel_processing_enabled is not None:
        raw[_SETTINGS_PARALLEL] = bool(parallel_processing_enabled)
    utils.write_raw_user_settings(user_id, raw)
    return get_documents_config(user_id)


def _upload_bytes_to_s3(
    file_bytes: bytes,
    s3_key: str,
    *,
    content_type: str | None = None,
    inline_pdf: bool = False,
) -> dict[str, Any] | None:
    bucket = utils.ensure_s3_bucket()
    if not bucket:
        logger.error("s3_bucket is not configured")
        return None
    try:
        s3_client = boto3.client(
            service_name="s3", region_name=utils.bedrock_region
        )
        put_params: dict[str, Any] = {
            "Bucket": bucket,
            "Key": s3_key,
            "Body": file_bytes,
        }
        if content_type and content_type != "no info":
            put_params["ContentType"] = content_type
        if inline_pdf:
            put_params["ContentDisposition"] = "inline"
        s3_client.put_object(**put_params)
        url = utils.generate_presigned_get(bucket, s3_key)
        if not url and utils.sharing_url:
            parts = [quote(p) for p in s3_key.split("/")]
            url = f"{utils.sharing_url.rstrip('/')}/{'/'.join(parts)}"
        return {"s3_key": s3_key, "url": url}
    except Exception:
        logger.error("S3 upload failed for %s: %s", s3_key, traceback.format_exc())
        return None


def _delete_s3_key(s3_key: str) -> None:
    if not s3_key:
        return
    try:
        bucket = utils.ensure_s3_bucket()
        s3_client = boto3.client(
            service_name="s3", region_name=utils.bedrock_region
        )
        s3_client.delete_object(Bucket=bucket, Key=s3_key)
    except Exception:
        logger.warning("S3 delete failed for %s: %s", s3_key, traceback.format_exc())


def _public_url_for_key(s3_key: str | None) -> str | None:
    if not s3_key:
        return None
    bucket = utils.ensure_s3_bucket()
    signed = utils.generate_presigned_get(bucket, s3_key)
    if signed:
        return signed
    if not utils.sharing_url:
        return None
    parts = [quote(p) for p in s3_key.split("/")]
    return f"{utils.sharing_url.rstrip('/')}/{'/'.join(parts)}"


def _extract_text_body(
    src: Path,
    *,
    user_id: str,
    use_fmp: bool,
    parallel: bool,
) -> tuple[str, Path | None]:
    """Return (markdown body, pdf work dir or None)."""
    suffix = src.suffix.lower()
    work_dir: Path | None = None
    if suffix == ".pdf":
        from application.documents.pdf2text import pdf_to_text

        work_dir = (
            ensure_documents_layout(user_id) / "out" / ".pdf_pages" / src.stem
        )
        work_dir.mkdir(parents=True, exist_ok=True)
        body = pdf_to_text(
            src,
            use_foundation_model=use_fmp,
            work_dir=work_dir,
            parallel_pages=bool(parallel and use_fmp),
        )
        return body, work_dir

    if suffix in {".md", ".markdown", ".txt", ".text", ".rst", ".html", ".htm", ".csv", ".json"}:
        return src.read_text(encoding="utf-8", errors="replace"), None

    # Office / unknown: best-effort plain read or placeholder
    try:
        return src.read_text(encoding="utf-8", errors="replace"), None
    except Exception:
        return f"# {src.name}\n\n(텍스트 추출을 지원하지 않는 형식입니다.)\n", None


def _is_native_markdown(path: Path | str) -> bool:
    return Path(path).suffix.lower() in _NATIVE_MARKDOWN_EXTS


def _write_meta_and_markdown(
    user_id: str,
    src: Path,
    body: str,
    *,
    use_fmp: bool,
    work_dir: Path | None,
) -> tuple[Path, Path, Path]:
    extracted_at = _now_iso()
    md_dir = markdowns_dir(user_id)
    j_dir = json_dir(user_id)
    md_name = f"{src.stem}.md"
    json_name = f"{src.stem}.json"
    md_path = md_dir / md_name
    json_path = j_dir / json_name
    meta_sidecar = md_dir / f"{md_name}.metadata.json"

    # Native .md/.markdown: keep bytes as-is (no PDF→markdown conversion header).
    if _is_native_markdown(src):
        if src.is_file():
            md_path.write_bytes(src.read_bytes())
        else:
            md_path.write_text((body or "").rstrip() + "\n", encoding="utf-8")
    else:
        header = (
            f"---\nsource_file: \"{src.name}\"\n"
            f"extracted_by: \"{user_id}\"\n"
            f"extracted_at: \"{extracted_at}\"\n---\n\n"
        )
        md_text = header + (body or "").strip() + "\n"
        md_path.write_text(md_text, encoding="utf-8")

    page_count = 0
    if work_dir is not None:
        pages = work_dir / "pages"
        if pages.is_dir():
            page_count = len(list(pages.glob("page_*.png")))

    meta: dict[str, Any] = {
        "filename": md_name,
        "json_filename": json_name,
        "metadata_filename": f"{md_name}.metadata.json",
        "extracted_at": extracted_at,
        "extracted_by": user_id,
        "source": {
            "filename": src.name,
            "bytes": src.stat().st_size if src.is_file() else 0,
            "suffix": src.suffix.lower(),
        },
        "page_count": page_count,
        "char_count": (
            md_path.stat().st_size
            if _is_native_markdown(src) and md_path.is_file()
            else len(body or "")
        ),
        "foundation_model_parser": bool(
            use_fmp and src.suffix.lower() == ".pdf"
        ),
        "native_markdown": _is_native_markdown(src),
        "markdown_path": str(md_path.resolve()),
        "json_path": str(json_path.resolve()),
    }
    json_path.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # Managed KB rejects BOOLEAN metadata (STRING / NUMBER / STRING_LIST only), so
    # use the Documents builder that writes is_confidential as "true"/"false".
    owners = [utils.sanitize_user_path_segment(user_id) or str(user_id)]
    kb_meta = utils.build_documents_md_metadata_document(
        owners=owners,
        acl_names=[utils.identity_email(user_id) or owners[0]],
        original_url=documents_s3_uri(user_id, DOCS_SUBDIR, src.name),
    )
    meta_sidecar.write_text(
        json.dumps(kb_meta, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return md_path, json_path, meta_sidecar


def _publish_outputs(
    user_id: str,
    src: Path,
    md_path: Path,
    json_path: Path,
    meta_sidecar: Path,
) -> dict[str, str | None]:
    content_type = utils.get_contents_type(src.name)
    doc_key = documents_s3_key(user_id, DOCS_SUBDIR, src.name)
    md_key = documents_s3_key(user_id, MARKDOWN_SUBDIR, md_path.name)
    json_key = documents_s3_key(user_id, JSON_SUBDIR, json_path.name)
    meta_key = documents_s3_key(user_id, MARKDOWN_SUBDIR, meta_sidecar.name)

    src_bytes = src.read_bytes()
    _upload_bytes_to_s3(
        src_bytes,
        doc_key,
        content_type=content_type if isinstance(content_type, str) else None,
        inline_pdf=src.suffix.lower() == ".pdf",
    )
    _upload_bytes_to_s3(
        md_path.read_bytes(),
        md_key,
        content_type="text/markdown; charset=utf-8",
    )
    _upload_bytes_to_s3(
        json_path.read_bytes(),
        json_key,
        content_type="application/json",
    )
    _upload_bytes_to_s3(
        meta_sidecar.read_bytes(),
        meta_key,
        content_type="application/json",
    )
    return {
        "doc_s3_key": doc_key,
        "md_s3_key": md_key,
        "json_s3_key": json_key,
        "meta_s3_key": meta_key,
        "pdf_url": _public_url_for_key(doc_key) if src.suffix.lower() == ".pdf" else None,
        "md_url": _public_url_for_key(md_key),
    }


def _bind_progress_hook(user_id: str, *, file_i: int | None = None, file_n: int | None = None):
    from application.documents import pdf2text

    def _hook(**kwargs: Any) -> None:
        file_name = kwargs.get("file")
        page = kwargs.get("page")
        page_n = kwargs.get("page_n")
        pct = kwargs.get("pct")
        aggregated = bool(kwargs.get("aggregated"))
        detail = (kwargs.get("detail") or "").strip()
        message = (kwargs.get("message") or detail or "Documents 동기화 진행 중…").strip()
        progress = {
            "file": file_name,
            "file_i": kwargs.get("file_i") if kwargs.get("file_i") is not None else file_i,
            "file_n": kwargs.get("file_n") if kwargs.get("file_n") is not None else file_n,
            "page": page,
            "page_n": page_n,
            "pct": pct,
            "aggregated": aggregated,
        }
        _update_sync_state(
            user_id,
            status="running",
            message=message,
            progress=progress,
        )

    pdf2text.set_progress_hook(_hook)


def _clear_progress_hook() -> None:
    from application.documents import pdf2text

    pdf2text.set_progress_hook(None)


def _parse_and_finalize(
    user_id: str,
    filename: str,
    *,
    use_fmp: bool,
    parallel: bool,
    file_i: int | None = None,
    file_n: int | None = None,
) -> dict[str, Any]:
    safe_src = resolve_doc_source(user_id, filename)
    if safe_src is None:
        raise DocumentsServiceError("Invalid document name", 400)
    src = safe_src
    if not src.is_file():
        raise DocumentsServiceError(f"Document not found: {filename}", 404)

    _upsert_entry(
        user_id,
        {
            "filename": filename,
            "status": "extracting",
            "updated_at": _now_iso(),
        },
    )
    native_md = _is_native_markdown(src)
    _update_sync_state(
        user_id,
        status="running",
        message=(
            f"{filename} 마크다운 등록 중…"
            if native_md
            else f"{filename} 변환 중…"
        ),
        progress={
            "file": filename,
            "file_i": file_i,
            "file_n": file_n,
            "page": None,
            "page_n": None,
            "pct": 0 if native_md else None,
            "aggregated": False,
        },
    )
    if not native_md:
        _bind_progress_hook(user_id, file_i=file_i, file_n=file_n)
    try:
        if native_md:
            body = ""
            work_dir = None
        else:
            body, work_dir = _extract_text_body(
                src, user_id=user_id, use_fmp=use_fmp, parallel=parallel
            )
        md_path, json_path, meta_sidecar = _write_meta_and_markdown(
            user_id, src, body, use_fmp=use_fmp, work_dir=work_dir
        )
        published = _publish_outputs(
            user_id, src, md_path, json_path, meta_sidecar
        )
        entry = {
            "filename": filename,
            "display_name": filename,
            "original_filename": filename,
            "status": "extracted",
            "bytes": src.stat().st_size,
            "md_file": md_path.name,
            "md_path": str(md_path),
            "json_path": str(json_path),
            "md_bytes": md_path.stat().st_size,
            "extracted_at": _now_iso(),
            "created_at": _now_iso(),
            "foundation_model_parser": use_fmp and src.suffix.lower() == ".pdf",
            "parallel_processing": parallel and use_fmp,
            "native_markdown": native_md,
            **published,
        }
        return _upsert_entry(user_id, entry)
    except Exception as exc:
        logger.error("Parse failed for %s: %s", filename, traceback.format_exc())
        _upsert_entry(
            user_id,
            {
                "filename": filename,
                "status": "error",
                "error": str(exc),
                "updated_at": _now_iso(),
            },
        )
        raise
    finally:
        if not native_md:
            _clear_progress_hook()


def _pending_sync_filenames(user_id: str) -> list[str]:
    data = _load_list(user_id)
    pending: list[str] = []
    for doc in data.get("documents") or []:
        status = (doc.get("status") or "").strip()
        filename = safe_doc_name(doc.get("filename"))
        if not filename:
            if doc.get("filename"):
                logger.warning("Skipping unsafe registry filename: %r", doc.get("filename"))
            continue
        if status in {"uploaded", "extracting", "error"}:
            src = resolve_doc_source(user_id, filename)
            if src is not None and src.is_file():
                pending.append(filename)
            continue
        # Re-parse when markdown missing
        if status == "extracted":
            stem = Path(filename).stem
            src = resolve_doc_source(user_id, filename)
            if (
                not _resolve_local_markdown(user_id, stem)
                and src is not None
                and src.is_file()
            ):
                pending.append(filename)
    return pending


def _run_sync_job(user_id: str, *, filenames: list[str] | None = None) -> None:
    key = _user_key(user_id)
    cfg = get_documents_config(user_id)
    use_fmp = cfg["foundation_model_parser_enabled"]
    parallel = cfg["parallel_processing_enabled"]
    try:
        targets = list(filenames or _pending_sync_filenames(user_id))
        if not targets:
            _update_sync_state(
                user_id,
                status="unchanged",
                message="No files changed since last run. Nothing to update.",
                error=None,
                progress={
                    "file": None,
                    "file_i": None,
                    "file_n": None,
                    "page": None,
                    "page_n": None,
                    "pct": None,
                    "aggregated": False,
                },
            )
            return

        _update_sync_state(
            user_id,
            status="running",
            message="Documents 동기화를 백그라운드에서 실행 중입니다.",
            error=None,
            progress={
                "file": targets[0],
                "file_i": 1,
                "file_n": len(targets),
                "page": None,
                "page_n": None,
                "pct": 0,
                "aggregated": False,
            },
        )

        errors: list[str] = []
        for i, filename in enumerate(targets, start=1):
            job_key = f"{key}:{filename}"
            with _parse_lock:
                _parse_jobs[job_key] = {
                    "filename": filename,
                    "started_at": _now_iso(),
                    "status": "extracting",
                }
            try:
                _parse_and_finalize(
                    user_id,
                    filename,
                    use_fmp=bool(use_fmp),
                    parallel=bool(parallel),
                    file_i=i,
                    file_n=len(targets),
                )
            except Exception as exc:
                errors.append(f"{filename}: {exc}")
            finally:
                with _parse_lock:
                    _parse_jobs.pop(job_key, None)

        extracted_ok = len(errors) < len(targets)
        if extracted_ok:
            _update_sync_state(
                user_id,
                status="running",
                message="Knowledge Base data source 동기화 중…",
                progress={
                    "file": None,
                    "file_i": len(targets),
                    "file_n": len(targets),
                    "pct": 100,
                    "aggregated": False,
                },
            )
            try:
                from application.services import documents_kb

                kb_sync = documents_kb.sync_documents_data_source(user_id)
                if kb_sync:
                    logger.info(
                        "Documents KB sync: ds=%s job=%s",
                        kb_sync.get("data_source_name"),
                        kb_sync.get("ingestion_job_id"),
                    )
                else:
                    logger.warning("Documents KB sync returned no result for %s", user_id)
            except Exception:
                logger.error(
                    "Documents KB sync failed for %s: %s",
                    user_id,
                    traceback.format_exc(),
                )

        if errors and not extracted_ok:
            _update_sync_state(
                user_id,
                status="error",
                error="; ".join(errors),
                message="Documents 동기화에 실패했습니다.",
                progress={
                    "file": None,
                    "file_i": len(targets),
                    "file_n": len(targets),
                    "pct": 100,
                },
            )
        elif errors:
            _update_sync_state(
                user_id,
                status="ready",
                error="; ".join(errors),
                message=(
                    "Documents markdown 추출이 일부 완료되었고 "
                    "Knowledge Base sync를 시작했습니다."
                ),
                last_success_at=_now_iso(),
                progress={
                    "file": None,
                    "file_i": len(targets),
                    "file_n": len(targets),
                    "page": None,
                    "page_n": None,
                    "pct": 100,
                    "aggregated": False,
                },
            )
        else:
            _update_sync_state(
                user_id,
                status="ready",
                message=(
                    "Documents 동기화가 완료되었습니다. "
                    "Knowledge Base data source sync를 시작했습니다."
                ),
                error=None,
                last_success_at=_now_iso(),
                progress={
                    "file": None,
                    "file_i": len(targets),
                    "file_n": len(targets),
                    "page": None,
                    "page_n": None,
                    "pct": 100,
                    "aggregated": False,
                },
            )
    finally:
        with _sync_lock:
            _sync_running.discard(key)


def start_sync(
    user_id: str,
    *,
    filenames: list[str] | None = None,
) -> dict[str, Any]:
    """Enqueue markdown extraction sync (no conversation map)."""
    key = _user_key(user_id)
    with _sync_lock:
        if key in _sync_running:
            return get_sync_status(user_id)
        _sync_running.add(key)

    _update_sync_state(
        user_id,
        status="queued",
        message="Documents 동기화 대기 중…",
        error=None,
        progress={
            "file": None,
            "file_i": None,
            "file_n": None,
            "page": None,
            "page_n": None,
            "pct": None,
            "aggregated": False,
        },
    )
    threading.Thread(
        target=_run_sync_job,
        kwargs={"user_id": user_id, "filenames": filenames},
        daemon=True,
    ).start()
    return get_sync_status(user_id)


def upload_document(
    user_id: str,
    file_bytes: bytes,
    file_name: str,
    *,
    use_fmp: bool | None = None,
    parallel: bool | None = None,
    parse_async: bool = True,
) -> dict[str, Any]:
    if not file_bytes:
        raise DocumentsServiceError("Empty file", 400)
    if len(file_bytes) > _MAX_BYTES:
        raise DocumentsServiceError(
            f"파일이 너무 큽니다 (최대 {_MAX_BYTES // (1024 * 1024)}MB).",
            400,
        )
    safe_name = sanitize_filename(file_name)
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise DocumentsServiceError(f"Unsupported file type: {ext or '(none)'}", 400)

    cfg = get_documents_config(user_id)
    if use_fmp is None:
        use_fmp = cfg["foundation_model_parser_enabled"]
    if parallel is None:
        parallel = cfg["parallel_processing_enabled"]

    dest = docs_dir(user_id) / safe_name
    dest.write_bytes(file_bytes)

    content_type = utils.get_contents_type(safe_name)
    doc_key = documents_s3_key(user_id, DOCS_SUBDIR, safe_name)
    uploaded = _upload_bytes_to_s3(
        file_bytes,
        doc_key,
        content_type=content_type if isinstance(content_type, str) else None,
        inline_pdf=ext == ".pdf",
    )

    entry = {
        "filename": safe_name,
        "display_name": safe_name,
        "original_filename": file_name,
        "status": "uploaded",
        "bytes": len(file_bytes),
        "created_at": _now_iso(),
        "doc_s3_key": doc_key,
        "pdf_url": (uploaded or {}).get("url") if ext == ".pdf" else None,
        "pdf_available": ext == ".pdf",
    }
    entry = _upsert_entry(user_id, entry)

    if parse_async:
        start_sync(user_id, filenames=[safe_name])
        entry["status"] = "extracting"
        entry = _upsert_entry(user_id, entry)
        return entry

    return entry


def enrich_document(doc: dict[str, Any], user_id: str) -> dict[str, Any]:
    out = dict(doc)
    filename = safe_doc_name(out.get("filename")) or ""
    if not filename:
        out["md_available"] = False
        out["pdf_available"] = False
        return out
    stem = Path(filename).stem
    md_path = _resolve_local_markdown(user_id, stem)
    json_path = json_dir(user_id) / f"{stem}.json"
    src_path = resolve_doc_source(user_id, filename)

    out["md_available"] = bool(md_path and md_path.is_file())
    out["pdf_available"] = (
        src_path is not None
        and src_path.is_file()
        and Path(filename).suffix.lower() == ".pdf"
    )
    if md_path and md_path.is_file():
        out["md_file"] = md_path.name
        out["md_path"] = str(md_path)
        out["md_bytes"] = md_path.stat().st_size
        out["md_viewer_url"] = f"/api/documents/{quote(filename)}/markdown"
        if not out.get("md_s3_key"):
            out["md_s3_key"] = documents_s3_key(user_id, MARKDOWN_SUBDIR, md_path.name)
        if not out.get("md_url"):
            out["md_url"] = _public_url_for_key(out.get("md_s3_key"))
        out["md_workspace_path"] = str(md_path)
    if json_path.is_file():
        out["json_path"] = str(json_path)
        out["meta_available"] = True
    if src_path.is_file():
        out["bytes"] = out.get("bytes") or src_path.stat().st_size
        out["pdf_api_url"] = f"/api/documents/{quote(filename)}/pdf"
        if not out.get("doc_s3_key"):
            out["doc_s3_key"] = documents_s3_key(user_id, DOCS_SUBDIR, filename)
        if out["pdf_available"] and not out.get("pdf_url"):
            out["pdf_url"] = _public_url_for_key(out.get("doc_s3_key"))
    if out.get("status") == "extracted" and not out.get("md_available"):
        # stale flag — prefer filesystem truth
        out["status"] = "uploaded"
    elif out.get("md_available") and out.get("status") in {
        "extracting",
        "uploaded",
        "error",
        "queued",
    }:
        # Sync was interrupted (e.g. server restart) after markdown was written.
        out["status"] = "extracted"
        if filename:
            _upsert_entry(
                user_id,
                {
                    "filename": filename,
                    "status": "extracted",
                    "md_file": out.get("md_file"),
                    "md_path": out.get("md_path"),
                    "extracted_at": out.get("extracted_at") or _now_iso(),
                    "updated_at": _now_iso(),
                },
            )
    return out


def list_documents(user_id: str) -> list[dict[str, Any]]:
    ensure_documents_layout(user_id)
    data = _load_list(user_id)
    docs = [enrich_document(d, user_id) for d in (data.get("documents") or [])]
    # Newest first
    docs.sort(
        key=lambda d: d.get("extracted_at") or d.get("created_at") or "",
        reverse=True,
    )
    return docs


def delete_document(user_id: str, filename: str) -> None:
    safe = sanitize_filename(filename)
    if safe != _nfc(os.path.basename(filename)):
        # still allow exact registry names
        safe = _nfc(os.path.basename(filename))
    stem = Path(safe).stem
    root = Path(get_user_documents_dir(user_id))
    paths = [
        docs_dir(user_id) / safe,
        markdowns_dir(user_id) / f"{stem}.md",
        markdowns_dir(user_id) / f"{stem}.md.metadata.json",
        root / _LEGACY_MARKDOWN_SUBDIR / f"{stem}.md",
        root / _LEGACY_MARKDOWN_SUBDIR / f"{stem}.md.metadata.json",
        json_dir(user_id) / f"{stem}.json",
    ]
    for path in paths:
        try:
            if path.is_file():
                path.unlink()
        except OSError as exc:
            logger.warning("Failed to delete %s: %s", path, exc)

    for sub, name in (
        (DOCS_SUBDIR, safe),
        (MARKDOWN_SUBDIR, f"{stem}.md"),
        (MARKDOWN_SUBDIR, f"{stem}.md.metadata.json"),
        (_LEGACY_MARKDOWN_SUBDIR, f"{stem}.md"),
        (_LEGACY_MARKDOWN_SUBDIR, f"{stem}.md.metadata.json"),
        (JSON_SUBDIR, f"{stem}.json"),
    ):
        _delete_s3_key(documents_s3_key(user_id, sub, name))

    if not _remove_entry(user_id, safe):
        # try original filename key
        _remove_entry(user_id, filename)


def resolve_source_path(user_id: str, filename: str) -> Path:
    safe = _nfc(os.path.basename(filename))
    path = (docs_dir(user_id) / safe).resolve()
    try:
        path.relative_to(docs_dir(user_id).resolve())
    except ValueError as exc:
        raise DocumentsServiceError("Invalid document name", 400) from exc
    if not path.is_file():
        raise DocumentsServiceError(f"Document not found: {filename}", 404)
    return path


def resolve_markdown_path(user_id: str, filename: str) -> Path:
    safe = _nfc(os.path.basename(filename))
    stem = Path(safe).stem
    found = _resolve_local_markdown(user_id, stem)
    if not found:
        raise DocumentsServiceError(f"Markdown not found: {filename}", 404)
    return found.resolve()


def markdown_viewer_html(md_text: str, title: str) -> str:
    """Render Documents markdown with the ob-note-style HTML viewer pipeline."""
    from application.viewer_html import build_markdown_viewer_page

    return build_markdown_viewer_page(title or "Markdown", md_text or "")
