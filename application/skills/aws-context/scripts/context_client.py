"""AWS Context API helpers for the aws-context skill.

Adapted from aws-context/MCP/search-context/context_client.py.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import boto3
from botocore.config import Config

logger = logging.getLogger("aws-context.client")

_SCRIPTS = Path(__file__).resolve().parent
_SKILL_DIR = _SCRIPTS.parent
# application/skills/aws-context → application
_APP_DIR = _SKILL_DIR.parent.parent
_APP_CONFIG = _APP_DIR / "config.json"
_SKILL_CONFIG = _SKILL_DIR / "config.json"


def config_path() -> Path:
    env = os.environ.get("AWS_CONTEXT_CONFIG")
    if env:
        return Path(env)
    if _APP_CONFIG.is_file():
        return _APP_CONFIG
    return _SKILL_CONFIG


def _read_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as f:
        data = json.load(f)
    return data if isinstance(data, dict) else {}


def load_config() -> dict[str, Any]:
    """Load agent-skills application config; skill config only fills missing keys.

    Document retrieval must use ``managed_knowledge_base_id`` created by
    agent-skills (``agent-skills-managed-kb``), not another project's KB.
    """
    env = os.environ.get("AWS_CONTEXT_CONFIG")
    cfg: dict[str, Any] = {}
    sources: list[str] = []
    if env:
        path = Path(env)
        if not path.is_file():
            raise FileNotFoundError(f"AWS_CONTEXT_CONFIG not found: {path}")
        cfg.update(_read_json(path))
        sources.append(str(path))
    else:
        if _SKILL_CONFIG.is_file():
            cfg.update(_read_json(_SKILL_CONFIG))
            sources.append(str(_SKILL_CONFIG))
        if _APP_CONFIG.is_file():
            # Application config is the source of truth for this app's managed KB.
            cfg.update(_read_json(_APP_CONFIG))
            sources.append(str(_APP_CONFIG))
    if not cfg:
        raise FileNotFoundError(
            "config.json not found. Expected application/config.json "
            "or skills/aws-context/config.json, or set AWS_CONTEXT_CONFIG."
        )
    kb_id = managed_kb_id(cfg)
    if not kb_id:
        raise RuntimeError(
            "managed_knowledge_base_id missing — agent-skills Documents managed KB "
            "is not configured in application/config.json."
        )
    cfg["_config_sources"] = sources
    return cfg


def managed_kb_id(cfg: dict[str, Any] | None = None) -> str:
    data = cfg if cfg is not None else load_config()
    return (
        str(data.get("managed_knowledge_base_id") or "").strip()
        or str(data.get("knowledge_base_id") or "").strip()
    )


def managed_kb_name(cfg: dict[str, Any] | None = None) -> str:
    data = cfg if cfg is not None else load_config()
    return (
        str(data.get("managed_knowledge_base_name") or "").strip()
        or str(data.get("knowledge_base_name") or "").strip()
        or "agent-skills-managed-kb"
    )


def to_json(payload: Any) -> str:
    return json.dumps(_jsonable(payload), ensure_ascii=False, indent=2)


def _jsonable(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items() if k != "ResponseMetadata"}
    if isinstance(obj, list):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, bytes):
        return obj.decode("utf-8", errors="replace")
    return obj


def context_client(region: str | None = None):
    cfg = load_config()
    return boto3.client(
        "context",
        region_name=region or cfg.get("region") or "us-west-2",
        config=Config(read_timeout=180, retries={"max_attempts": 5}),
    )


def bedrock_agent_client(region: str | None = None):
    cfg = load_config()
    return boto3.client(
        "bedrock-agent",
        region_name=region or cfg.get("region") or "us-west-2",
    )


def bedrock_runtime_client(region: str | None = None):
    cfg = load_config()
    return boto3.client(
        "bedrock-agent-runtime",
        region_name=region or cfg.get("region") or "us-west-2",
        config=Config(read_timeout=180, retries={"max_attempts": 5}),
    )


def _require_agent_context(cfg: dict[str, Any]) -> str:
    ac_id = str(cfg.get("agent_context_id") or "").strip()
    if not ac_id:
        raise RuntimeError(
            "agent_context_id missing. Document retrieve uses "
            "managed_knowledge_base_id; Search/Traverse/SQL/AgenticRetrieve "
            "need an Agent Context connected to agent-skills-managed-kb."
        )
    return ac_id


def _cell_value(cell: dict[str, Any]) -> Any:
    for key in (
        "stringValue",
        "longValue",
        "doubleValue",
        "booleanValue",
        "nullValue",
    ):
        if key in cell:
            return None if key == "nullValue" else cell[key]
    return cell


def rows_to_table(resp: dict[str, Any]) -> dict[str, Any]:
    columns = [c.get("name") for c in resp.get("columnMetadata", [])]
    rows = []
    for row in resp.get("rows", []):
        values = row.get("values") or []
        rows.append([_cell_value(v) if isinstance(v, dict) else v for v in values])
    return {"columns": columns, "rows": rows}


def search(
    query: str,
    *,
    search_type: str = "AUTO",
    max_results: int = 10,
) -> dict[str, Any]:
    cfg = load_config()
    client = context_client(cfg.get("region"))
    resp = client.search_agent_context(
        agentContextId=_require_agent_context(cfg),
        query=query,
        searchType=search_type or "AUTO",
        maxResults=max(1, min(int(max_results), 50)),
    )
    return {
        "ok": True,
        "agent_context_id": _require_agent_context(cfg),
        "items": _jsonable(resp.get("items") or []),
        "nextToken": resp.get("nextToken"),
    }


def traverse(
    node_id: str,
    *,
    direction: str = "BOTH",
    max_depth: int = 1,
    max_results: int = 20,
) -> dict[str, Any]:
    cfg = load_config()
    client = context_client(cfg.get("region"))
    resp = client.traverse_agent_context(
        agentContextId=_require_agent_context(cfg),
        nodeId=node_id,
        maxResults=max(1, min(int(max_results), 50)),
        traversalStrategy={
            "direction": direction or "BOTH",
            "maxDepth": max(1, min(int(max_depth), 3)),
        },
    )
    return {
        "ok": True,
        "nodeId": node_id,
        "items": _jsonable(resp.get("items") or []),
        "nextToken": resp.get("nextToken"),
    }


def execute_sql(
    statement: str,
    *,
    table_arns: list[str] | None = None,
    connection_id: str | None = None,
) -> dict[str, Any]:
    cfg = load_config()
    client = context_client(cfg.get("region"))
    arns = table_arns or [cfg["glue_query_table_arn"]]
    conn = connection_id or cfg["glue_connection_id"]
    resp = client.execute_sql(
        agentContextId=_require_agent_context(cfg),
        connectionId=conn,
        query={
            "sql": {
                "statement": statement,
                "tables": [{"glueTableArn": arn} for arn in arns],
            }
        },
    )
    table = rows_to_table(resp)
    return {
        "ok": True,
        "connection_id": conn,
        "tables": arns,
        **table,
    }


def _https_s3_to_s3_uri(uri: str) -> str | None:
    """Map virtual-hosted S3 HTTPS URL to ``s3://bucket/key``."""
    text = (uri or "").strip()
    if not text.startswith(("http://", "https://")):
        return None
    from urllib.parse import unquote, urlparse

    parsed = urlparse(text)
    host = (parsed.netloc or "").lower()
    path = unquote(parsed.path or "").lstrip("/")
    if not path:
        return None
    # bucket.s3.region.amazonaws.com/key or bucket.s3.amazonaws.com/key
    if ".s3." in host and host.endswith(".amazonaws.com"):
        bucket = host.split(".s3.", 1)[0]
        if bucket:
            return f"s3://{bucket}/{path}"
    if host.startswith("s3.") and host.endswith(".amazonaws.com"):
        # path-style: s3.region.amazonaws.com/bucket/key
        bucket, _, key = path.partition("/")
        if bucket and key:
            return f"s3://{bucket}/{key}"
    return None


_DEFAULT_VAULT_URL = "https://vault.my-agentic-ai.click"
_VAULT_KEY_RE = re.compile(
    r"^[^/]+/vault/(.+\.(?:md|markdown))$", re.IGNORECASE
)
_DOCUMENTS_MARKDOWN_KEY_RE = re.compile(
    r"^(?:session-uploads/)?"
    r"[^/]+/documents/(?:(?:projects|drawings)/)?markdown/"
    r"([^/]+\.(?:md|markdown))$",
    re.IGNORECASE,
)
_DOCUMENTS_DOCS_KEY_RE = re.compile(
    r"^(?:session-uploads/)?"
    r"[^/]+/documents/(?:(?:projects|drawings)/)?docs/"
    r"([^/]+)$",
    re.IGNORECASE,
)


def _vault_base_url(cfg: dict[str, Any] | None = None) -> str:
    cfg = cfg or {}
    env = (os.environ.get("OB_DOCS_URL") or os.environ.get("OB_NOTE_URL") or "").strip()
    return (
        env
        or str(cfg.get("ob_docs_url") or cfg.get("ob_note_url") or "").strip()
        or _DEFAULT_VAULT_URL
    ).rstrip("/")


def _is_ob_note_bucket(bucket: str, cfg: dict[str, Any] | None = None) -> bool:
    b = (bucket or "").strip()
    if not b:
        return False
    cfg = cfg or {}
    configured = str(cfg.get("ob_note_s3_bucket") or "").strip()
    if configured and b == configured:
        return True
    return b.startswith("storage-for-ob-note")


def _vault_note_path_from_key(key: str, cfg: dict[str, Any] | None = None) -> str | None:
    """Return vault-relative note path from an S3 object key, if it is a vault .md."""
    raw = (key or "").lstrip("/")
    if not raw:
        return None
    cfg = cfg or {}
    prefix = str(cfg.get("ob_note_s3_prefix") or "").lstrip("/")
    if prefix and not prefix.endswith("/"):
        prefix = f"{prefix}/"
    if prefix and raw.startswith(prefix):
        rest = raw[len(prefix) :]
        if rest.lower().endswith((".md", ".markdown")):
            return rest
    match = _VAULT_KEY_RE.match(raw)
    return match.group(1) if match else None


def _vault_note_viewer_url(note_path: str, cfg: dict[str, Any] | None = None) -> str:
    from urllib.parse import quote

    note = (note_path or "").lstrip("/")
    return f"{_vault_base_url(cfg)}/?note={quote(note, safe='')}"


def _sharing_base(
    sharing_url: str | None = None, cfg: dict[str, Any] | None = None
) -> str:
    cfg = cfg or {}
    return (
        (sharing_url or "").strip()
        or str(cfg.get("sharing_url") or "").strip()
        or ""
    ).rstrip("/")


def _documents_viewer_url_from_key(
    key: str,
    *,
    sharing_url: str | None = None,
    cfg: dict[str, Any] | None = None,
    origin: str | None = None,
) -> str | None:
    """Map Documents S3 keys to authenticated ``/api/documents/...`` viewers."""
    from urllib.parse import quote

    raw = (key or "").lstrip("/")
    if not raw or raw.lower().startswith("api/documents/"):
        return None
    base = (origin or "").rstrip("/") or _sharing_base(sharing_url, cfg)
    md = _DOCUMENTS_MARKDOWN_KEY_RE.match(raw)
    if md:
        name = md.group(1)
        path = f"/api/documents/{quote(name, safe='')}/markdown"
        return f"{base}{path}" if base else path
    docs = _DOCUMENTS_DOCS_KEY_RE.match(raw)
    if docs:
        name = docs.group(1)
        path = f"/api/documents/{quote(name, safe='')}/pdf"
        return f"{base}{path}" if base else path
    return None


def _normalize_document_http_url(
    url: str,
    *,
    cfg: dict[str, Any] | None = None,
    sharing_url: str | None = None,
) -> str:
    """Rewrite CF/SPA-trap links to vault / Documents API viewers."""
    from urllib.parse import unquote, urlparse

    u = (url or "").strip()
    if not u.startswith(("http://", "https://")):
        return u
    if "X-Amz-Signature=" in u or "X-Amz-Algorithm=" in u:
        return u
    parsed = urlparse(u)
    path = unquote(parsed.path or "").lstrip("/")
    if path.lower().startswith("api/documents/"):
        return u

    note = _vault_note_path_from_key(path, cfg)
    if note:
        if "note=" in (parsed.query or ""):
            return u
        host = (parsed.hostname or "").lower()
        vault_host = urlparse(_vault_base_url(cfg)).hostname or ""
        if not (host and vault_host and host == vault_host.lower()):
            return _vault_note_viewer_url(note, cfg)

    origin = ""
    if parsed.scheme and parsed.netloc:
        origin = f"{parsed.scheme}://{parsed.netloc}"
    docs_viewer = _documents_viewer_url_from_key(
        path, sharing_url=sharing_url, cfg=cfg, origin=origin
    )
    if docs_viewer:
        return docs_viewer
    return u


def _presigned_get_for_s3(
    bucket: str,
    key: str,
    *,
    cfg: dict[str, Any] | None = None,
    expires_in: int = 3600,
) -> str | None:
    """Short-lived S3 GET URL (virtual-hosted) for non-vault project objects."""
    from urllib.parse import quote

    b = (bucket or "").strip()
    k = (key or "").lstrip("/")
    if not b or not k:
        return None
    region = str((cfg or {}).get("region") or "us-west-2")
    name = (os.path.basename(k) or "download").replace('"', "").replace("\r", "").replace(
        "\n", ""
    )
    ascii_name = name.encode("ascii", "ignore").decode("ascii").strip(" .") or "download"
    disposition = (
        f'inline; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(name)}'
    )
    try:
        client = boto3.client(
            service_name="s3",
            region_name=region,
            endpoint_url=f"https://s3.{region}.amazonaws.com",
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "virtual"},
            ),
        )
        return client.generate_presigned_url(
            ClientMethod="get_object",
            Params={
                "Bucket": b,
                "Key": k,
                "ResponseContentDisposition": disposition,
            },
            ExpiresIn=max(60, int(expires_in)),
            HttpMethod="GET",
        )
    except Exception:
        logger.warning("presigned GET failed for s3://%s/%s", b, k, exc_info=True)
        return None


def _s3_uri_to_http(
    uri: str | None,
    sharing_url: str | None,
    *,
    cfg: dict[str, Any] | None = None,
) -> str | None:
    """Map ``s3://bucket/key`` → viewer/_presigned HTTPS URL when available.

    Ob-note vault markdown → ``{ob_docs_url}/?note=…``.
    Documents markdown/docs → ``/api/documents/...``.
    Other keys → S3_presigned GET (fallback: sharing_url + key).
    """
    if not uri or not isinstance(uri, str):
        return None
    u = uri.strip()
    converted = _https_s3_to_s3_uri(u)
    if converted:
        u = converted
    elif u.startswith("http://") or u.startswith("https://"):
        return _normalize_document_http_url(
            u, cfg=cfg, sharing_url=sharing_url
        )
    if not u.startswith("s3://"):
        return None
    rest = u[5:]
    slash = rest.find("/")
    if slash < 0:
        return None
    bucket = rest[:slash]
    key = rest[slash + 1 :]
    if not key:
        return None

    if _is_ob_note_bucket(bucket, cfg) or _vault_note_path_from_key(key, cfg):
        note = _vault_note_path_from_key(key, cfg)
        if note:
            return _vault_note_viewer_url(note, cfg)

    docs_viewer = _documents_viewer_url_from_key(
        key, sharing_url=sharing_url, cfg=cfg
    )
    if docs_viewer:
        return docs_viewer

    signed = _presigned_get_for_s3(bucket, key, cfg=cfg)
    if signed:
        return signed

    base = _sharing_base(sharing_url, cfg)
    if not base:
        return None
    from urllib.parse import quote

    parts = [quote(p, safe="") for p in key.split("/")]
    return f"{base}/{'/'.join(parts)}"


def _title_from_document_id(document_id: str | None) -> str:
    if not document_id:
        return "Document"
    name = str(document_id).rstrip("/").split("/")[-1] or "Document"
    # Drop common sidecar suffixes for display.
    for suffix in (".md.metadata.json", ".metadata.json"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
            break
    return name


def _prop_string(props: dict[str, Any], key: str) -> str | None:
    raw = props.get(key)
    if isinstance(raw, dict):
        value = raw.get("stringValue")
        if isinstance(value, str) and value.strip():
            return value.strip()
        return None
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


def _extract_s3_uri(value: str | None) -> str | None:
    """Return an ``s3://…`` URI embedded in a Context document id / property."""
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if text.startswith("s3://"):
        return text
    idx = text.find("s3://")
    if idx >= 0:
        return text[idx:]
    return None


def _normalize_original_url(
    raw: str | None, *, doc_s3_uri: str | None = None
) -> str | None:
    """Ensure original_url is a full ``s3://bucket/key`` when possible."""
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text.startswith("s3://") or text.startswith("http://") or text.startswith(
        "https://"
    ):
        return text
    # Legacy relative key (e.g. ksdyb/documents/docs/foo.pdf) → s3://bucket/key
    if doc_s3_uri and doc_s3_uri.startswith("s3://"):
        rest = doc_s3_uri[5:]
        slash = rest.find("/")
        if slash > 0:
            bucket = rest[:slash]
            return f"s3://{bucket}/{text.lstrip('/')}"
    return text


def _original_url_by_document(
    items: list[Any],
) -> dict[str, str]:
    """Map markdown/document ``s3://`` URI → ``original_url`` from NODE attributes."""
    out: dict[str, str] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        if str(item.get("entityType") or "").upper() != "NODE":
            continue
        props = item.get("properties") or {}
        if not isinstance(props, dict):
            continue
        doc_s3 = _extract_s3_uri(
            _prop_string(props, "documentId")
            or _prop_string(props, "sourceUri")
            or _prop_string(props, "url")
        )
        attrs_raw = _prop_string(props, "attributes")
        if not attrs_raw:
            continue
        try:
            attrs = json.loads(attrs_raw)
        except (json.JSONDecodeError, TypeError):
            continue
        if not isinstance(attrs, dict):
            continue
        original = _normalize_original_url(
            attrs.get("original_url")
            if isinstance(attrs.get("original_url"), str)
            else None,
            doc_s3_uri=doc_s3,
        )
        if not original:
            continue
        keys: list[str] = []
        if doc_s3:
            keys.append(doc_s3)
        # Also index by basename stem so DOCUMENT chunks can match.
        for key in keys:
            out[key] = original
            # match without query / trailing slash variants
            out[key.rstrip("/")] = original
    return out


def _lookup_original_url(
    doc_id: str | None, mapping: dict[str, str]
) -> str | None:
    if not doc_id:
        return None
    key = str(doc_id).strip()
    if key in mapping:
        return mapping[key]
    embedded = _extract_s3_uri(key)
    if embedded and embedded in mapping:
        return mapping[embedded]
    return None


def _is_junk_chunk_text(text: str | None) -> bool:
    """True for Bedrock extracted-text URL blobs / URL-only chunks."""
    t = (text or "").strip()
    if not t:
        return True
    lower = t.lower()
    if "fmkb-ing-extracted-text" in lower:
        return True
    # Presigned / raw S3 object URLs with little prose.
    first_line = t.split("\n", 1)[0].strip()
    if first_line.startswith(("http://", "https://")):
        remainder = t[len(first_line) :].strip()
        if not remainder or len(remainder) < 40:
            return True
        if "amazonaws.com" in first_line and (
            "X-Amz-" in first_line or "response-content" in first_line
        ):
            return True
    return False


_SOURCE_FILE_RE = re.compile(
    r'(?m)^source_file:\s*"([^"]+)"\s*$'
)


def _s3_key_parts(s3_uri: str | None) -> tuple[str, list[str]] | None:
    s3 = _extract_s3_uri(s3_uri)
    if not s3 or not s3.startswith("s3://"):
        return None
    rest = s3[5:]
    slash = rest.find("/")
    if slash < 0:
        return None
    bucket = rest[:slash]
    key = rest[slash + 1 :]
    if not key:
        return None
    return bucket, key.split("/")


def _looks_like_mistaken_docs_markdown(
    original: str | None, doc_id: str | None
) -> bool:
    """True when original is ``…/docs/<same-stem>.md`` as the markdown docId.

    That pattern usually means a markdown→docs path swap kept the ``.md``
    extension (or stale ASCII-sanitized KB metadata), not a real upload.
    """
    orig_parts = _s3_key_parts(original)
    doc_parts = _s3_key_parts(doc_id)
    if not orig_parts or not doc_parts:
        return False
    _, o_parts = orig_parts
    _, d_parts = doc_parts
    if len(o_parts) < 3 or len(d_parts) < 3:
        return False
    if o_parts[-2] != "docs" or d_parts[-2] != "markdown":
        return False
    o_name = o_parts[-1]
    d_name = d_parts[-1]
    if not o_name.lower().endswith(".md"):
        return False
    return o_name == d_name


def _infer_original_url_from_markdown(
    doc_id: str | None, text: str | None = None
) -> str | None:
    """Infer ``s3://…/documents/docs/<file>`` from markdown documentId + frontmatter."""
    parsed = _s3_key_parts(doc_id)
    if not parsed:
        return None
    bucket, parts = parsed
    # Expect ``{user}/documents/markdown/{stem}.md``
    if len(parts) < 3 or parts[-2] != "markdown":
        return None
    docs_prefix = "/".join(parts[:-2] + ["docs"])
    source_file = None
    if text:
        match = _SOURCE_FILE_RE.search(text)
        if match:
            source_file = match.group(1).strip()
    if not source_file:
        stem = parts[-1]
        if stem.endswith(".md"):
            stem = stem[: -len(".md")]
        if not stem:
            return None
        # Default: PDF extraction pipeline; native .md uploads set source_file.
        source_file = f"{stem}.pdf"
    # source_file may already be a relative key; keep basename only.
    source_file = source_file.replace("\\", "/").split("/")[-1]
    return f"s3://{bucket}/{docs_prefix}/{source_file}"


def _resolve_original_url(
    doc_id: str | None,
    *,
    text: str | None = None,
    mapping: dict[str, str] | None = None,
) -> str | None:
    found = _lookup_original_url(doc_id, mapping or {})
    if found and not _looks_like_mistaken_docs_markdown(found, doc_id):
        return found
    inferred = _infer_original_url_from_markdown(doc_id, text)
    if inferred:
        return inferred
    return found


def _slim_retrieved_context(
    items: list[Any],
    *,
    sharing_url: str | None = None,
    original_url_by_doc: dict[str, str] | None = None,
    cfg: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Flatten retrievedContext for tool-result UI (citations / text first)."""
    mapping = original_url_by_doc or {}
    out: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        # Skip graph NODE rows — metadata is applied onto DOCUMENT chunks.
        if str(item.get("entityType") or "").upper() == "NODE":
            continue
        content = item.get("content") or {}
        text = ""
        mime = None
        if isinstance(content, dict):
            text = content.get("text") or ""
            mime = content.get("mimeType")
        elif isinstance(content, str):
            text = content
        # Drop Bedrock extracted-text URL blobs — they pollute Reference snippets.
        if _is_junk_chunk_text(text):
            continue
        doc_id = item.get("documentId")
        uri = item.get("uri") or (
            doc_id if isinstance(doc_id, str) and doc_id.startswith("s3://") else None
        )
        original_url = _resolve_original_url(
            str(uri or doc_id) if (uri or doc_id) else None,
            text=text,
            mapping=mapping,
        )
        # Document (markdown) URL for the main Reference link; original_url is separate.
        url = item.get("url") or _s3_uri_to_http(
            uri or doc_id, sharing_url, cfg=cfg
        )
        if url:
            url = _s3_uri_to_http(url, sharing_url, cfg=cfg) or url
        if original_url:
            original_url = (
                _s3_uri_to_http(original_url, sharing_url, cfg=cfg) or original_url
            )
        entry: dict[str, Any] = {
            "documentId": doc_id,
            "entityType": item.get("entityType"),
            "text": text,
            "title": item.get("title")
            or _title_from_document_id(str(doc_id) if doc_id else None),
        }
        if uri:
            entry["uri"] = uri
        if url:
            entry["url"] = url
        if original_url:
            entry["original_url"] = original_url
        if mime:
            entry["mimeType"] = mime
        for key in ("score", "source", "location"):
            if item.get(key) is not None:
                entry[key] = item[key]
        out.append(entry)
    return out


def _sources_for_groundness(
    citations: list[Any],
    retrieved: list[dict[str, Any]],
    *,
    sharing_url: str | None = None,
    cfg: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Deduped source list for UI ### Reference / model groundness."""
    by_id: dict[str, dict[str, Any]] = {}

    def _better_snippet(candidate: str, current: str) -> bool:
        if _is_junk_chunk_text(candidate):
            return False
        if _is_junk_chunk_text(current):
            return True
        return len(candidate) > len(current)

    def _upsert(
        doc_id: str | None,
        *,
        text: str = "",
        title: str | None = None,
        original_url: str | None = None,
    ) -> None:
        if not doc_id:
            return
        key = str(doc_id)
        snippet = "" if _is_junk_chunk_text(text) else (text or "")
        if key not in by_id:
            uri = key if key.startswith("s3://") else None
            resolved_original = original_url or _resolve_original_url(
                key, text=text
            )
            if resolved_original:
                resolved_original = (
                    _s3_uri_to_http(resolved_original, sharing_url, cfg=cfg)
                    or resolved_original
                )
            url = _s3_uri_to_http(uri or key, sharing_url, cfg=cfg)
            entry = {
                "documentId": key,
                "title": title or _title_from_document_id(key),
                "uri": uri,
                "url": url,
                "content": snippet[:300],
            }
            if resolved_original:
                entry["original_url"] = resolved_original
            by_id[key] = entry
            return
        existing = by_id[key]
        if snippet and _better_snippet(snippet, existing.get("content") or ""):
            existing["content"] = snippet[:300]
        if title and existing.get("title") in (None, "", "Document"):
            existing["title"] = title
        if original_url and not existing.get("original_url"):
            existing["original_url"] = (
                _s3_uri_to_http(original_url, sharing_url, cfg=cfg) or original_url
            )
        elif not existing.get("original_url"):
            inferred = _resolve_original_url(key, text=text)
            if inferred:
                existing["original_url"] = (
                    _s3_uri_to_http(inferred, sharing_url, cfg=cfg) or inferred
                )

    for item in retrieved:
        if not isinstance(item, dict):
            continue
        _upsert(
            item.get("documentId") or item.get("uri"),
            text=str(item.get("text") or ""),
            title=item.get("title"),
            original_url=item.get("original_url")
            if isinstance(item.get("original_url"), str)
            else None,
        )

    for cite in citations:
        if not isinstance(cite, dict):
            continue
        for ref in cite.get("references") or []:
            if not isinstance(ref, dict):
                continue
            _upsert(ref.get("documentId") or ref.get("uri"))

    return list(by_id.values())


def agentic_retrieve(message: str, *, session_id: str | None = None) -> dict[str, Any]:
    cfg = load_config()
    client = context_client(cfg.get("region"))
    sharing_url = (cfg.get("sharing_url") or "").strip() or None
    kwargs: dict[str, Any] = {
        "agentContextId": _require_agent_context(cfg),
        "messages": [{"role": "USER", "content": message}],
    }
    if session_id:
        kwargs["sessionId"] = session_id

    preview = (message[:80] + "…") if len(message) > 80 else message
    logger.info(
        "agentic_retrieve start agentContextId=%s session=%s message=%r",
        cfg.get("agent_context_id"),
        bool(session_id),
        preview,
    )
    t0 = time.monotonic()
    try:
        resp = client.agentic_retrieve(**kwargs)
    except Exception:
        logger.exception(
            "agentic_retrieve API failed after %.1fs message=%r",
            time.monotonic() - t0,
            preview,
        )
        raise

    citations = _jsonable(resp.get("citations") or [])
    raw_retrieved = _jsonable(resp.get("retrievedContext") or [])
    original_url_by_doc = _original_url_by_document(raw_retrieved)
    retrieved = _slim_retrieved_context(
        raw_retrieved,
        sharing_url=sharing_url,
        original_url_by_doc=original_url_by_doc,
        cfg=cfg,
    )
    sources = _sources_for_groundness(
        citations, retrieved, sharing_url=sharing_url, cfg=cfg
    )
    answer = resp.get("answer") or ""
    # sources / citations first so Agent UI stream truncation still shows them.
    out = {
        "ok": True,
        "sourceCount": len(sources),
        "citationCount": len(citations),
        "retrievedCount": len(retrieved),
        "sources": sources,
        "citations": citations,
        "retrievedContext": retrieved,
        "answer": answer,
    }
    payload_bytes = len(to_json(out))
    doc_ids = [str(s.get("documentId")) for s in sources if s.get("documentId")]
    logger.info(
        "agentic_retrieve done elapsed=%.1fs sources=%s citations=%s retrieved=%s "
        "answer_chars=%s payload_bytes=%s docs=%s",
        time.monotonic() - t0,
        len(sources),
        len(citations),
        len(retrieved),
        len(answer),
        payload_bytes,
        doc_ids[:5],
    )
    return out


def kb_retrieve(query: str, *, max_results: int = 8) -> dict[str, Any]:
    """Retrieve documents from the agent-skills Managed Knowledge Base."""
    cfg = load_config()
    kb_id = managed_kb_id(cfg)
    kb_name = managed_kb_name(cfg)
    sharing_url = (cfg.get("sharing_url") or "").strip() or None
    n = max(1, min(int(max_results), 50))
    client = bedrock_runtime_client(cfg.get("region"))
    logger.info("kb_retrieve kb=%s name=%s query=%r", kb_id, kb_name, query[:80])
    resp = client.retrieve(
        knowledgeBaseId=kb_id,
        retrievalQuery={"text": query},
        retrievalConfiguration={
            "managedSearchConfiguration": {"numberOfResults": n},
        },
    )

    retrieved: list[dict[str, Any]] = []
    for result in resp.get("retrievalResults") or []:
        content = result.get("content") or {}
        text = content.get("text") if isinstance(content, dict) else ""
        loc = result.get("location") or {}
        s3 = loc.get("s3Location") if isinstance(loc, dict) else {}
        uri = ""
        if isinstance(s3, dict):
            uri = str(s3.get("uri") or "")
        metadata = result.get("metadata") or {}
        doc_id = None
        if isinstance(metadata, dict):
            doc_id = metadata.get("x-amz-bedrock-kb-source-uri") or metadata.get(
                "sourceUri"
            )
        raw_id = str(doc_id or uri or "") or None
        s3_uri = (
            _extract_s3_uri(raw_id)
            or _https_s3_to_s3_uri(uri)
            or _https_s3_to_s3_uri(raw_id or "")
        )
        document_id = s3_uri or raw_id
        retrieved.append(
            {
                "documentId": document_id,
                "entityType": "DOCUMENT",
                "text": text or "",
                "title": _title_from_document_id(document_id),
                "uri": s3_uri or document_id,
                "url": _s3_uri_to_http(
                    s3_uri or document_id, sharing_url, cfg=cfg
                ),
                "score": result.get("score"),
            }
        )

    sources = _sources_for_groundness(
        [], retrieved, sharing_url=sharing_url, cfg=cfg
    )
    return {
        "ok": True,
        "knowledge_base_id": kb_id,
        "knowledge_base_name": kb_name,
        "sourceCount": len(sources),
        "retrievedCount": len(retrieved),
        "sources": sources,
        "retrievedContext": retrieved,
    }


def status() -> dict[str, Any]:
    cfg = load_config()
    kb_id = managed_kb_id(cfg)
    out: dict[str, Any] = {
        "ok": True,
        "config": {
            "projectName": cfg.get("projectName"),
            "region": cfg.get("region"),
            "managed_knowledge_base_id": kb_id,
            "managed_knowledge_base_name": managed_kb_name(cfg),
            "sharing_url": cfg.get("sharing_url"),
            "agent_context_id": cfg.get("agent_context_id"),
            "agent_context_name": cfg.get("agent_context_name"),
            "config_sources": cfg.get("_config_sources"),
        },
    }

    try:
        kb = bedrock_agent_client(cfg.get("region")).get_knowledge_base(
            knowledgeBaseId=kb_id
        )["knowledgeBase"]
        out["managedKnowledgeBase"] = {
            "id": kb.get("knowledgeBaseId"),
            "name": kb.get("name"),
            "status": kb.get("status"),
            "type": (kb.get("knowledgeBaseConfiguration") or {}).get("type"),
        }
        sources = bedrock_agent_client(cfg.get("region")).list_data_sources(
            knowledgeBaseId=kb_id
        ).get("dataSourceSummaries") or []
        out["managedKnowledgeBase"]["dataSources"] = [
            {
                "id": ds.get("dataSourceId"),
                "name": ds.get("name"),
                "status": ds.get("status"),
            }
            for ds in sources
        ]
    except Exception as e:
        out["managedKnowledgeBaseError"] = str(e)

    ac_id = str(cfg.get("agent_context_id") or "").strip()
    if not ac_id:
        out["agentContext"] = None
        out["agentContextNote"] = (
            "application/config.json에 유효한 Agent Context가 없습니다. "
            "문서 조회는 managed_knowledge_base_id Retrieve를 사용합니다."
        )
        return out

    try:
        ac = context_client(cfg.get("region")).get_agent_context(agentContextId=ac_id)
        mappings = ac.get("connectionMappings") or []
        kb_arns = []
        for mapping in mappings:
            if str(mapping.get("type") or "") != "BEDROCK_KNOWLEDGE_BASE":
                continue
            conn_arn = str(mapping.get("connectionId") or "")
            conn_id = conn_arn.rsplit("/", 1)[-1]
            try:
                conn = context_client(cfg.get("region")).get_connection(
                    connectionId=conn_id
                )
                loc = ((conn.get("dataSource") or {}).get("location") or {})
                kb_arns.append(
                    {
                        "connection_id": conn.get("id"),
                        "name": conn.get("name"),
                        "knowledge_base_arn": loc.get("arn"),
                    }
                )
            except Exception as conn_err:
                kb_arns.append({"connection_id": conn_id, "error": str(conn_err)})
        out["agentContext"] = {
            "id": ac.get("id"),
            "name": ac.get("name"),
            "status": ac.get("status"),
            "knowledgeBases": kb_arns,
        }
        connected_ids = []
        for item in kb_arns:
            arn = str(item.get("knowledge_base_arn") or "")
            if arn:
                connected_ids.append(arn.rsplit("/", 1)[-1])
        if kb_id and kb_id not in connected_ids:
            out["agentContextWarning"] = (
                f"Agent Context KB {connected_ids or ['(none)']} != "
                f"agent-skills managed KB {kb_id}. "
                "문서 조회는 retrieve(Managed KB Retrieve)를 사용하세요."
            )
    except Exception as e:
        out["agentContextError"] = str(e)
    return out
