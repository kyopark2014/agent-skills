"""Documents API — upload, markdown extraction, and Managed KB sync."""

from __future__ import annotations

import logging
from urllib.parse import unquote

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel

from application.api.routes_auth import require_user_id
from application.services import documents_service as docs

logger = logging.getLogger("routes_documents")

router = APIRouter(prefix="/api/documents", tags=["documents"])


class DocumentsConfigPut(BaseModel):
    foundation_model_parser_enabled: bool | None = None
    parallel_processing_enabled: bool | None = None


def _safe_name(name: str) -> str:
    cleaned = docs._nfc(unquote(name or ""))
    cleaned = cleaned.replace("\\", "/").split("/")[-1]
    if not cleaned or cleaned in {".", ".."}:
        raise HTTPException(status_code=400, detail="Invalid document name")
    return cleaned


@router.get("/config")
def get_config(request: Request):
    user_id = require_user_id(request)
    return docs.get_documents_config(user_id)


@router.put("/config")
def put_config(request: Request, body: DocumentsConfigPut):
    user_id = require_user_id(request)
    return docs.put_documents_config(
        user_id,
        foundation_model_parser_enabled=body.foundation_model_parser_enabled,
        parallel_processing_enabled=body.parallel_processing_enabled,
    )


@router.get("/status")
def get_status(request: Request):
    user_id = require_user_id(request)
    return docs.get_sync_status(user_id)


@router.post("/sync")
def sync_documents(request: Request):
    """Extract markdown for pending uploads and sync the Managed Knowledge Base."""
    user_id = require_user_id(request)
    return docs.start_sync(user_id)


@router.get("/list")
def list_documents(request: Request):
    user_id = require_user_id(request)
    documents = docs.list_documents(user_id)
    return {
        "documents": documents,
        "doc_count": len(documents),
    }


@router.post("/upload")
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    parse: int = Query(
        1,
        description="1=start sync after upload, 0=upload only (caller starts /sync)",
    ),
):
    user_id = require_user_id(request)
    file_name = docs.sanitize_filename(file.filename or "")
    file_bytes = await file.read()
    try:
        entry = docs.upload_document(
            user_id,
            file_bytes,
            file_name,
            parse_async=bool(parse),
        )
        return {"ok": True, "document": entry}
    except docs.DocumentsServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.delete("/{filename}")
def delete_document(request: Request, filename: str):
    user_id = require_user_id(request)
    name = _safe_name(filename)
    try:
        docs.delete_document(user_id, name)
        return {"ok": True}
    except docs.DocumentsServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.get("/{filename}/pdf")
def get_pdf(request: Request, filename: str):
    user_id = require_user_id(request)
    name = _safe_name(filename)
    try:
        path = docs.resolve_source_path(user_id, name)
    except docs.DocumentsServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    if path.suffix.lower() != ".pdf":
        # Still serve original for non-pdf via same button label in some cases
        return FileResponse(
            path,
            filename=path.name,
            media_type="application/octet-stream",
        )
    return FileResponse(
        path,
        filename=path.name,
        media_type="application/pdf",
        content_disposition_type="inline",
    )


@router.get("/{filename}/markdown")
def get_markdown(
    request: Request,
    filename: str,
    download: int = Query(0),
):
    user_id = require_user_id(request)
    name = _safe_name(filename)
    try:
        path = docs.resolve_markdown_path(user_id, name)
    except docs.DocumentsServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    text = path.read_text(encoding="utf-8", errors="replace")
    if download:
        return Response(
            content=text.encode("utf-8"),
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{path.name}"'
            },
        )
    html_doc = docs.markdown_viewer_html(text, path.name)
    return HTMLResponse(html_doc)
