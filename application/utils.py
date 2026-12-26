import logging
import sys
import json
import traceback
import unicodedata
import boto3
import os
import re
from urllib import parse
from urllib.parse import quote
from contextlib import contextmanager
from botocore.exceptions import ClientError

logging.basicConfig(
    level=logging.INFO,  # Default to INFO level
    format='%(filename)s:%(lineno)d | %(message)s',
    handlers=[
        logging.StreamHandler(sys.stderr)
    ]
)
logger = logging.getLogger("utils")

aws_access_key = os.environ.get('AWS_ACCESS_KEY_ID')
aws_secret_key = os.environ.get('AWS_SECRET_ACCESS_KEY')
aws_session_token = os.environ.get('AWS_SESSION_TOKEN')

workingDir = os.path.dirname(os.path.abspath(__file__))
config_path = os.path.join(workingDir, "config.json")
favorite_tools_path = os.path.join(workingDir, "favorite_tools.json")
# Local session root for per-user artifacts/skills (no S3 Files /mnt mount).
SESSION_STORAGE_DIR = os.environ.get(
    "SESSION_STORAGE_DIR",
    os.path.join(workingDir, ".session_storage"),
)
SKILLS_DIR = os.path.join(workingDir, "skills")


def sanitize_user_path_segment(user_id: str | None) -> str | None:
    """Return a safe single path segment for per-user workspace folders, or None."""
    if not user_id:
        return None
    raw = str(user_id).strip()
    # Never treat opaque signed session cookies as folder names.
    if raw.startswith("v1.") and raw.count(".") >= 2:
        logger.warning("Refusing signed session token as artifacts path segment")
        return None
    if len(raw) > 128:
        logger.warning("Refusing oversized user_id as artifacts path segment")
        return None
    # Collapse path separators so user_id cannot escape the intended prefix.
    segment = (
        raw
        .replace("/", "_")
        .replace("\\", "_")
        .replace("..", "_").lower()
    )
    return segment or None


def get_user_artifacts_dir(user_id: str | None) -> str:
    """Absolute path to {SESSION_STORAGE_DIR}/{user_id}/artifacts (does not create)."""
    segment = sanitize_user_path_segment(user_id)
    if not segment:
        segment = "default"
    return os.path.join(SESSION_STORAGE_DIR, segment, "artifacts")


def ensure_user_artifacts_dir(user_id: str | None) -> str:
    """Create {SESSION_STORAGE_DIR}/{user_id}/artifacts if needed and return it."""
    segment = sanitize_user_path_segment(user_id)
    if not segment:
        raise ValueError(
            "Invalid user_id for artifacts path; expected a plain user id, "
            "not a signed session cookie"
        )
    artifacts_dir = os.path.join(SESSION_STORAGE_DIR, segment, "artifacts")
    os.makedirs(artifacts_dir, exist_ok=True)
    logger.info("user artifacts dir ready: %s", artifacts_dir)
    return artifacts_dir


# Chat "Load files" attachments under .session_storage/{user}/upload/
UPLOAD_SUBDIR = "upload"
LOAD_FILE_MAX_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB (large DXF)
LOAD_FILE_ALLOWED_EXTENSIONS = {
    ".pdf",
    ".txt",
    ".md",
    ".markdown",
    ".csv",
    ".doc",
    ".docx",
    ".ppt",
    ".pptx",
    ".xls",
    ".xlsx",
    ".html",
    ".htm",
    ".json",
    ".py",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".yml",
    ".yaml",
    ".xml",
    ".rst",
    ".dxf",
    ".dwg",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
}


def get_user_upload_dir(user_id: str | None) -> str:
    """Absolute path to {SESSION_STORAGE_DIR}/{user_id}/upload (does not create)."""
    segment = sanitize_user_path_segment(user_id) or "default"
    return os.path.join(SESSION_STORAGE_DIR, segment, UPLOAD_SUBDIR)


def ensure_user_upload_dir(user_id: str | None) -> str:
    """Create {SESSION_STORAGE_DIR}/{user_id}/upload if needed and return it."""
    segment = sanitize_user_path_segment(user_id)
    if not segment:
        raise ValueError(
            "Invalid user_id for upload path; expected a plain user id, "
            "not a signed session cookie"
        )
    upload_dir = os.path.join(SESSION_STORAGE_DIR, segment, UPLOAD_SUBDIR)
    os.makedirs(upload_dir, exist_ok=True)
    logger.info("user upload dir ready: %s", upload_dir)
    return upload_dir


def sanitize_load_filename(filename: str) -> str:
    """Validate Load-files extension and return a safe basename (overwrite-safe).

    macOS gives decomposed Hangul (NFD). Store the name as NFC so Linux and
    the agent look up the same path.
    """
    name = unicodedata.normalize("NFC", os.path.basename(filename or "").strip()) or "upload.bin"
    if name in {".", ".."} or "/" in name or "\\" in name:
        name = "upload.bin"
    name = name.replace("\x00", "_") or "upload.bin"
    ext = os.path.splitext(name)[1].lower()
    if ext not in LOAD_FILE_ALLOWED_EXTENSIONS:
        raise ValueError(f"Unsupported file type: {ext or '(none)'}")
    return name


def save_session_upload(
    filename: str,
    data: bytes,
    *,
    user_id: str | None = None,
) -> dict[str, object]:
    """Write a Load-files attachment under ``.session_storage/{user}/upload/``.

    Returns absolute ``workspace_path`` for chat ``files`` delivery.
    Same basename overwrites the previous file.
    """
    if data is None or len(data) == 0:
        raise ValueError("Empty file")
    if len(data) > LOAD_FILE_MAX_BYTES:
        raise ValueError("File exceeds the 2 GiB upload limit")

    safe_name = sanitize_load_filename(filename)
    upload_dir = ensure_user_upload_dir(user_id)
    dest = os.path.abspath(os.path.join(upload_dir, safe_name))
    # Ensure dest stays inside upload_dir (basename already sanitized).
    if os.path.commonpath([dest, os.path.abspath(upload_dir)]) != os.path.abspath(
        upload_dir
    ):
        raise ValueError("Invalid upload target")

    with open(dest, "wb") as f:
        f.write(data)

    content_type = _session_upload_content_type(safe_name)
    logger.info(
        "Load-file saved: user=%s file=%s path=%s bytes=%s",
        sanitize_user_path_segment(user_id) or "default",
        safe_name,
        dest,
        len(data),
    )
    return {
        "ok": True,
        "file_name": safe_name,
        "workspace_path": dest,
        "path": dest,
        "bytes": len(data),
        "content_type": content_type,
    }


def resolve_session_upload_path(user_id: str | None, filename: str) -> str | None:
    """Return absolute path if ``filename`` exists under the user's upload dir."""
    safe_name = unicodedata.normalize(
        "NFC", os.path.basename(filename or "").strip()
    )
    if not safe_name or safe_name in {".", ".."}:
        return None
    upload_dir = os.path.abspath(get_user_upload_dir(user_id))
    dest = os.path.abspath(os.path.join(upload_dir, safe_name))
    if os.path.commonpath([dest, upload_dir]) != upload_dir:
        return None
    if os.path.isfile(dest):
        return dest
    import unicode_paths

    resolved = unicode_paths.resolve_existing_path(dest)
    resolved = os.path.abspath(resolved)
    if os.path.commonpath([resolved, upload_dir]) != upload_dir:
        return None
    if not os.path.isfile(resolved):
        return None
    return resolved


def get_user_skills_dir(user_id: str | None) -> str:
    """Absolute path to {SESSION_STORAGE_DIR}/{user_id}/skills (does not create)."""
    segment = sanitize_user_path_segment(user_id) or "default"
    return os.path.join(SESSION_STORAGE_DIR, segment, "skills")


def ensure_user_skills_dir(user_id: str | None) -> str:
    """Create {SESSION_STORAGE_DIR}/{user_id}/skills if needed and return it."""
    segment = sanitize_user_path_segment(user_id)
    if not segment:
        raise ValueError(
            "Invalid user_id for skills path; expected a plain user id, "
            "not a signed session cookie"
        )
    skills_dir = os.path.join(SESSION_STORAGE_DIR, segment, "skills")
    os.makedirs(skills_dir, exist_ok=True)
    logger.info("user skills dir ready: %s", skills_dir)
    return skills_dir


def get_user_graph_dir(user_id: str | None) -> str:
    """Absolute path to {SESSION_STORAGE_DIR}/{user_id}/graph (does not create)."""
    segment = sanitize_user_path_segment(user_id)
    if not segment:
        segment = "default"
    return os.path.join(SESSION_STORAGE_DIR, segment, "graph")


def ensure_user_graph_dir(user_id: str | None) -> str:
    """Create session graph workspace: corpus/ + out/ (shared extract+publish).

    Returns the graph root: {SESSION_STORAGE_DIR}/{user_id}/graph
    """
    segment = sanitize_user_path_segment(user_id)
    if not segment:
        raise ValueError(
            "Invalid user_id for graph path; expected a plain user id, "
            "not a signed session cookie"
        )
    graph_dir = os.path.join(SESSION_STORAGE_DIR, segment, "graph")
    for name in ("corpus", "out"):
        os.makedirs(os.path.join(graph_dir, name), exist_ok=True)
    logger.info("user graph dir ready: %s", graph_dir)
    return graph_dir


def user_graph_html_path(user_id: str | None) -> str:
    """Published HTML: {SESSION_STORAGE_DIR}/{user_id}/graph/out/graph.html"""
    segment = sanitize_user_path_segment(user_id) or "default"
    return os.path.join(SESSION_STORAGE_DIR, segment, "graph", "out", "graph.html")


GRAPH_PATTERNS = ("pattern1", "pattern2", "pattern3")
DEFAULT_GRAPH_PATTERN = "pattern1"

_DEFAULT_USER_SETTINGS: dict[str, object] = {
    "knowledge_graph_enabled": True,
    "graph_pattern": DEFAULT_GRAPH_PATTERN,
    "documents_foundation_model_parser_enabled": True,
    "documents_parallel_processing_enabled": True,
}


def normalize_graph_pattern(value: object | None) -> str:
    raw = str(value or "").strip().lower().replace(" ", "").replace("_", "")
    aliases = {
        "pattern1": "pattern1",
        "p1": "pattern1",
        "1": "pattern1",
        "forceatlas": "pattern1",
        "pattern2": "pattern2",
        "p2": "pattern2",
        "2": "pattern2",
        "neo4j": "pattern2",
        "neo4jexplore": "pattern2",
        "pattern3": "pattern3",
        "p3": "pattern3",
        "3": "pattern3",
        "holistic": "pattern3",
        "holisticview": "pattern3",
    }
    return aliases.get(raw, DEFAULT_GRAPH_PATTERN)


def get_user_db_path(user_id: str | None) -> str:
    """Durable per-user tasks/messages DB: {SESSION_STORAGE_DIR}/{user_id}/{user_id}.db."""
    segment = sanitize_user_path_segment(user_id) or "default"
    return os.path.join(SESSION_STORAGE_DIR, segment, f"{segment}.db")


def get_user_settings_path(user_id: str | None) -> str:
    """Absolute path to {SESSION_STORAGE_DIR}/{user_id}/settings.json (does not create)."""
    segment = sanitize_user_path_segment(user_id) or "default"
    return os.path.join(SESSION_STORAGE_DIR, segment, "settings.json")


# Removed MCPs are dropped from saved selections.
# "memory" is no longer an MCP server: recall_memory is a built-in tool gated by
# the Settings Memory toggle (memory_enabled), so a saved "memory" selection is dropped.
_MCP_REMOVED = {"memory"}


def _normalize_mcp_list(value: object) -> list[str]:
    """Normalize a saved MCP selection, dropping removed MCPs."""
    kept = [
        item
        for item in (value if isinstance(value, list) else [])
        if not (isinstance(item, str) and item.strip().lower() in _MCP_REMOVED)
    ]
    return _normalize_string_list(kept)


def _normalize_string_list(value: object) -> list[str]:
    """Return a cleaned list of non-empty strings (stable order, no duplicates)."""
    if not isinstance(value, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            continue
        name = item.strip()
        if not name or name in seen:
            continue
        seen.add(name)
        out.append(name)
    return out


def load_user_settings(user_id: str | None) -> dict[str, object]:
    """Load per-user UI/feature settings. Missing file → defaults (KG on).

    ``skills`` / ``mcp_servers`` are omitted until the user has saved them so
    callers can fall back to favorite_tools.json.
    """
    settings = dict(_DEFAULT_USER_SETTINGS)
    path = get_user_settings_path(user_id)
    if not os.path.isfile(path):
        return settings
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            if "knowledge_graph_enabled" in raw:
                settings["knowledge_graph_enabled"] = bool(raw["knowledge_graph_enabled"])
            if "graph_pattern" in raw:
                settings["graph_pattern"] = normalize_graph_pattern(raw.get("graph_pattern"))
            if "skills" in raw:
                settings["skills"] = _normalize_string_list(raw.get("skills"))
            if "mcp_servers" in raw:
                settings["mcp_servers"] = _normalize_mcp_list(raw.get("mcp_servers"))
            if "documents_foundation_model_parser_enabled" in raw:
                settings["documents_foundation_model_parser_enabled"] = bool(
                    raw["documents_foundation_model_parser_enabled"]
                )
            if "documents_parallel_processing_enabled" in raw:
                settings["documents_parallel_processing_enabled"] = bool(
                    raw["documents_parallel_processing_enabled"]
                )
            for flag in (
                "guardrail_enabled",
                "memory_enabled",
                "llm_gateway_enabled",
            ):
                if flag in raw:
                    settings[flag] = bool(raw[flag])
            if "model_name" in raw and isinstance(raw.get("model_name"), str):
                name = raw["model_name"].strip()
                if name:
                    settings["model_name"] = name
    except (OSError, json.JSONDecodeError) as e:
        logger.warning("Failed to load user settings %s: %s", path, e)
    return settings


def save_user_settings(user_id: str | None, **updates: object) -> dict[str, object]:
    """Merge updates into per-user settings.json and return the full settings."""
    segment = sanitize_user_path_segment(user_id)
    if not segment:
        raise ValueError(
            "Invalid user_id for settings path; expected a plain user id, "
            "not a signed session cookie"
        )
    user_dir = os.path.join(SESSION_STORAGE_DIR, segment)
    os.makedirs(user_dir, exist_ok=True)
    settings = load_user_settings(user_id)
    for key, value in updates.items():
        if key == "knowledge_graph_enabled":
            settings[key] = bool(value)
        elif key == "graph_pattern":
            settings[key] = normalize_graph_pattern(value)
        elif key == "skills":
            settings[key] = _normalize_string_list(value)
        elif key == "mcp_servers":
            settings[key] = _normalize_mcp_list(value)
        elif key == "documents_foundation_model_parser_enabled":
            settings[key] = bool(value)
        elif key == "documents_parallel_processing_enabled":
            settings[key] = bool(value)
        elif key in (
            "guardrail_enabled",
            "memory_enabled",
            "llm_gateway_enabled",
        ):
            settings[key] = bool(value)
        elif key == "model_name":
            name = str(value or "").strip()
            if name:
                settings[key] = name
    path = get_user_settings_path(user_id)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2, ensure_ascii=False)
        f.write("\n")
    logger.info("user settings saved: %s -> %s", path, settings)
    return settings


def ensure_s3_bucket(bucket_name: str | None = None) -> str:
    """Return the configured storage bucket name (the installer creates it)."""
    return (bucket_name or s3_bucket or config.get("s3_bucket") or "").strip()


def identity_email(user_id: str | None) -> str | None:
    """Return the login email when *user_id* contains ``@``; else None."""
    if not user_id:
        return None
    value = str(user_id).strip()
    if "@" not in value:
        return None
    return value.lower() or None


def read_raw_user_settings(user_id: str | None) -> dict[str, object]:
    """Raw per-user settings.json contents ({} when missing or unreadable)."""
    path = get_user_settings_path(user_id)
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        logger.warning("Failed to read user settings %s: %s", path, e)
        return {}
    return dict(raw) if isinstance(raw, dict) else {}


def write_raw_user_settings(user_id: str | None, data: dict[str, object]) -> None:
    """Replace the per-user settings.json."""
    segment = sanitize_user_path_segment(user_id)
    if not segment:
        raise ValueError(
            "Invalid user_id for settings path; expected a plain user id, "
            "not a signed session cookie"
        )
    os.makedirs(os.path.join(SESSION_STORAGE_DIR, segment), exist_ok=True)
    with open(get_user_settings_path(user_id), "w", encoding="utf-8") as f:
        json.dump(dict(data), f, indent=2, ensure_ascii=False)
        f.write("\n")


def build_documents_md_metadata_document(
    *,
    owners: list[str] | tuple[str, ...] | None,
    original_url: str,
    team: str = "mycompany",
    is_confidential: bool = False,
    created_time: int | float | None = None,
    acl_names: list[str] | tuple[str, ...] | None = None,
) -> dict:
    """Bedrock KB ``.metadata.json`` body for a Documents markdown file.

    Managed KB accepts STRING / NUMBER / STRING_LIST only (BOOLEAN is rejected),
    so ``is_confidential`` is written as ``"true"`` / ``"false"``.
    """
    from datetime import datetime, timezone

    owner_list = [o.strip() for o in (owners or []) if o and str(o).strip()]
    if not owner_list:
        owner_list = ["default"]
    acl_list = [
        n.strip()
        for n in (acl_names if acl_names is not None else owner_list)
        if n and str(n).strip()
    ]
    created = (
        int(datetime.now(timezone.utc).timestamp())
        if created_time is None
        else int(created_time)
    )

    def _attr(attr_type: str, **kw: object) -> dict:
        value: dict = {"type": attr_type}
        if attr_type == "STRING":
            value["stringValue"] = kw.get("string_value") or ""
        elif attr_type == "NUMBER":
            value["numberValue"] = kw.get("number_value", 0)
        elif attr_type == "STRING_LIST":
            value["stringListValue"] = list(kw.get("string_list_value") or [])
        else:
            raise ValueError(f"Unsupported metadata type: {attr_type}")
        return {"value": value, "includeForEmbedding": False}

    doc: dict = {
        "metadataAttributes": {
            "owner": _attr("STRING_LIST", string_list_value=owner_list),
            "team": _attr("STRING", string_value=team),
            "created_time": _attr("NUMBER", number_value=created),
            "is_confidential": _attr(
                "STRING", string_value="true" if is_confidential else "false"
            ),
            "original_url": _attr("STRING", string_value=original_url or ""),
        }
    }
    access_control_list = [
        {"Name": name, "Type": "USER", "Access": "ALLOW"}
        for name in acl_list
        if name and name != "default"
    ]
    if access_control_list:
        doc["accessControlList"] = access_control_list
    return doc


def is_knowledge_graph_enabled(user_id: str | None) -> bool:
    """True when Conversation Map feature is on (default)."""
    return bool(load_user_settings(user_id).get("knowledge_graph_enabled", True))


def is_hybrid_graph_search_enabled() -> bool:
    """True when config.json hybrid_graph_search is enable (embedding vector search)."""
    cfg = load_config() or {}
    raw = str(cfg.get("hybrid_graph_search") or "").strip().lower()
    return raw in {"enable", "enabled", "on", "true", "1", "yes"}


def get_graph_pattern(user_id: str | None) -> str:
    """Selected Conversation Map HTML pattern (pattern1|pattern2|pattern3)."""
    return normalize_graph_pattern(
        load_user_settings(user_id).get("graph_pattern", DEFAULT_GRAPH_PATTERN)
    )


def get_user_skills_list_path(user_id: str | None) -> str:
    """Absolute path to {SESSION_STORAGE_DIR}/{user_id}/skills.list (does not create)."""
    segment = sanitize_user_path_segment(user_id) or "default"
    return os.path.join(SESSION_STORAGE_DIR, segment, "skills.list")


def _list_skill_dir_names(skills_dir: str) -> list[str]:
    """Return subdirectory names that contain SKILL.md."""
    if not os.path.isdir(skills_dir):
        return []
    names: list[str] = []
    try:
        entries = sorted(os.listdir(skills_dir))
    except OSError as e:
        logger.warning("Failed to list skills directory %s: %s", skills_dir, e)
        return []
    for entry in entries:
        if os.path.isfile(os.path.join(skills_dir, entry, "SKILL.md")):
            names.append(entry)
    return names


def _load_skills_list_file(path: str) -> list[str]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return [
                line.strip()
                for line in f
                if line.strip() and not line.strip().startswith("#")
            ]
    except FileNotFoundError:
        return []
    except OSError as e:
        logger.warning("Failed to read skills.list %s: %s", path, e)
        return []


def _seed_skill_names(user_id: str | None) -> list[str]:
    """Builtin application/skills.list + skill-creator dirs under the user skills path."""
    default_path = os.path.join(workingDir, "skills.list")
    builtin = _load_skills_list_file(default_path)
    user_skills = _list_skill_dir_names(get_user_skills_dir(user_id))
    merged: list[str] = []
    seen: set[str] = set()
    for name in builtin + user_skills:
        if name not in seen:
            merged.append(name)
            seen.add(name)
    return merged


def write_user_skills_list(user_id: str | None, names: list[str] | None = None) -> str:
    """Write {SESSION_STORAGE_DIR}/{user_id}/skills.list and return its path."""
    ensure_user_skills_dir(user_id)
    path = get_user_skills_list_path(user_id)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    merged = names if names is not None else _seed_skill_names(user_id)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(merged) + ("\n" if merged else ""))
    logger.info(
        "wrote user skills.list (%d skills) -> %s",
        len(merged),
        path,
    )
    return path


def update_user_skills_list(user_id: str | None) -> str:
    """Rewrite per-user skills.list from application/skills.list + user skills dir."""
    return write_user_skills_list(user_id)


def _builtin_skill_exists(name: str) -> bool:
    return os.path.isfile(os.path.join(workingDir, "skills", name, "SKILL.md"))


def _user_skill_exists(user_id: str | None, name: str) -> bool:
    return os.path.isfile(
        os.path.join(get_user_skills_dir(user_id), name, "SKILL.md")
    )


def ensure_user_skills_list(user_id: str | None) -> str:
    """Use {SESSION_STORAGE_DIR}/{user_id}/skills.list; create it if missing.

    When the file already exists, keep user ordering/custom entries, but:
    - append new builtin names from application/skills.list
    - append newly discovered skill-creator dirs under ``{user_id}/skills/``
    - drop entries whose SKILL.md no longer exists in builtin or user skills
    """
    ensure_user_skills_dir(user_id)
    path = get_user_skills_list_path(user_id)
    if not os.path.isfile(path):
        return write_user_skills_list(user_id)

    existing = _load_skills_list_file(path)
    kept = [
        name
        for name in existing
        if _builtin_skill_exists(name) or _user_skill_exists(user_id, name)
    ]
    seen = set(kept)
    default_path = os.path.join(workingDir, "skills.list")
    candidates = _load_skills_list_file(default_path) + _list_skill_dir_names(
        get_user_skills_dir(user_id)
    )
    appended = [name for name in candidates if name not in seen]
    updated = kept + appended
    if updated != existing:
        return write_user_skills_list(user_id, updated)
    logger.info(
        "using existing user skills.list (%d skills) -> %s",
        len(existing),
        path,
    )
    return path


def load_config():
    config = None

    try: 
        with open(config_path, "r", encoding="utf-8") as f:
            config = json.load(f)
    except Exception as e:
        logger.error(f"Error loading config: {e}")
        config = {}

        projectName = "agent-skills"
        session = boto3.Session()
        region = session.region_name
        config['region'] = region
        config['projectName'] = projectName
        
        sts = boto3.client("sts")
        response = sts.get_caller_identity()
        accountId = response["Account"]
        config['accountId'] = accountId
        config['s3_bucket'] = f'storage-for-agent-skills-{accountId}-{region}'
        
        with open(config_path, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2)    
    return config


def load_favorite_tools() -> dict[str, list[str]]:
    """Load favorite tool defaults for initial selections."""
    fallback = {"MCP": [], "SKILL": []}
    try:
        with open(favorite_tools_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        logger.warning("favorite_tools.json not found: %s", favorite_tools_path)
        return fallback
    except Exception as e:
        logger.warning("Failed to load favorite_tools.json: %s", e)
        return fallback

    if not isinstance(data, dict):
        return fallback

    favorites: dict[str, list[str]] = {}
    for key in ("MCP", "SKILL"):
        values = data.get(key, [])
        if isinstance(values, list):
            favorites[key] = [v for v in values if isinstance(v, str) and v.strip()]
        else:
            favorites[key] = []
    return favorites


def save_favorite_tools(*, skills: list[str] | None = None, mcp_servers: list[str] | None = None) -> dict[str, list[str]]:
    """Persist favorite tool defaults in favorite_tools.json."""
    favorites = load_favorite_tools()
    if skills is not None:
        favorites["SKILL"] = [v for v in skills if isinstance(v, str) and v.strip()]
    if mcp_servers is not None:
        favorites["MCP"] = [v for v in mcp_servers if isinstance(v, str) and v.strip()]

    with open(favorite_tools_path, "w", encoding="utf-8") as f:
        json.dump(favorites, f, ensure_ascii=False, indent=2)
    return favorites


def get_initial_tool_defaults() -> tuple[list[str], list[str]]:
    """Return initial skill/MCP defaults from favorite_tools.json."""
    favorite_tools = load_favorite_tools()
    default_skills = favorite_tools.get("SKILL") or []
    default_mcp_servers = _normalize_mcp_list(favorite_tools.get("MCP") or [])
    return default_skills, default_mcp_servers


def get_user_tool_defaults(user_id: str | None) -> tuple[list[str], list[str]]:
    """Per-user skill/MCP defaults from settings.json, else favorite_tools.json."""
    fav_skills, fav_mcp = get_initial_tool_defaults()
    settings = load_user_settings(user_id)
    skills = settings.get("skills")
    mcp_servers = settings.get("mcp_servers")
    return (
        list(skills) if isinstance(skills, list) else fav_skills,
        list(mcp_servers) if isinstance(mcp_servers, list) else fav_mcp,
    )


def save_user_tool_defaults(
    user_id: str | None,
    *,
    skills: list[str] | None = None,
    mcp_servers: list[str] | None = None,
) -> dict[str, object]:
    """Persist the user's last skill/MCP selection into settings.json."""
    updates: dict[str, object] = {}
    if skills is not None:
        updates["skills"] = skills
    if mcp_servers is not None:
        updates["mcp_servers"] = mcp_servers
    if not updates:
        return load_user_settings(user_id)
    return save_user_settings(user_id, **updates)


def get_user_task_feature_flags(user_id: str | None) -> dict[str, bool]:
    """Per-user Guardrail / Memory / LLM Gateway defaults shared by all tasks."""
    settings = load_user_settings(user_id)
    return {
        "guardrail_enabled": bool(settings.get("guardrail_enabled", False)),
        "memory_enabled": bool(settings.get("memory_enabled", True)),
        "llm_gateway_enabled": bool(settings.get("llm_gateway_enabled", False)),
    }


def get_user_preferred_model(user_id: str | None) -> str | None:
    """Per-user model_name from settings.json, or None when unset."""
    settings = load_user_settings(user_id)
    raw = settings.get("model_name")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


def save_user_task_feature_flags(
    user_id: str | None,
    *,
    guardrail_enabled: bool | None = None,
    memory_enabled: bool | None = None,
    llm_gateway_enabled: bool | None = None,
    model_name: str | None = None,
) -> dict[str, object]:
    """Persist shared task Settings (model + feature flags) into settings.json."""
    updates: dict[str, object] = {}
    if guardrail_enabled is not None:
        updates["guardrail_enabled"] = guardrail_enabled
    if memory_enabled is not None:
        updates["memory_enabled"] = memory_enabled
    if llm_gateway_enabled is not None:
        updates["llm_gateway_enabled"] = llm_gateway_enabled
    if model_name is not None and str(model_name).strip():
        updates["model_name"] = str(model_name).strip()
    if not updates:
        return load_user_settings(user_id)
    return save_user_settings(user_id, **updates)

config = load_config()

accountId = config.get('accountId')
if not accountId:
    sts = boto3.client("sts")
    response = sts.get_caller_identity()
    accountId = response["Account"]
    config['accountId'] = accountId
    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)

bedrock_region = config.get('region', 'us-west-2')
logger.info(f"bedrock_region: {bedrock_region}")
projectName = config.get('projectName', 'mop')
logger.info(f"projectName: {projectName}")


def persist_config_updates(updates):
    """Merge values fetched from Secrets Manager into config and write config.json."""
    global config
    if not updates:
        return
    changed = False
    for key, value in updates.items():
        if value is None:
            continue
        s = value.strip() if isinstance(value, str) else str(value)
        if not s:
            continue
        if config.get(key) != s:
            config[key] = s
            changed = True
    if not changed:
        return
    try:
        with open(config_path, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2, ensure_ascii=False)
        logger.info(
            "Saved Secrets Manager values to config.json: %s",
            ", ".join(str(k) for k in updates if updates.get(k)),
        )
    except Exception as e:
        logger.warning("Failed to write config.json: %s", e)


def get_llm_gateway_key() -> str:
    """Resolve LLM Gateway key: env ``LLM_GATEWAY_KEY`` first, then config.json."""
    env_key = (os.environ.get("LLM_GATEWAY_KEY") or "").strip()
    if env_key:
        return env_key
    return (load_config().get("llm_gateway_key") or "").strip()


def sync_llm_gateway_key_secret(key: str) -> None:
    """Best-effort upsert of ``{project}/llm-gateway-key`` for secret injection."""
    value = (key or "").strip()
    if not value:
        return
    os.environ["LLM_GATEWAY_KEY"] = value
    try:
        cfg = load_config()
        project = (cfg.get("projectName") or "agent-skills").strip() or "agent-skills"
        region_name = (
            (cfg.get("region") or "").strip()
            or os.environ.get("AWS_REGION")
            or os.environ.get("AWS_DEFAULT_REGION")
            or "us-west-2"
        )
        secret_name = f"{project}/llm-gateway-key"
        client = boto3.client("secretsmanager", region_name=region_name)
        try:
            client.put_secret_value(SecretId=secret_name, SecretString=value)
            logger.info("Updated Secrets Manager secret: %s", secret_name)
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
                raise
            client.create_secret(
                Name=secret_name,
                Description=f"LLM Gateway fallback API key for {project}",
                SecretString=value,
            )
            logger.info("Created Secrets Manager secret: %s", secret_name)
    except Exception as e:
        logger.debug("Could not sync LLM gateway key to Secrets Manager: %s", e)


def get_contents_type(file_name):
    lower = file_name.lower()
    if lower.endswith((".jpg", ".jpeg")):
        content_type = "image/jpeg"
    elif lower.endswith(".png"):
        content_type = "image/png"
    elif lower.endswith(".webp"):
        content_type = "image/webp"
    elif lower.endswith(".gif"):
        content_type = "image/gif"
    elif lower.endswith(".pdf"):
        content_type = "application/pdf"
    elif lower.endswith(".txt"):
        content_type = "text/plain"
    elif lower.endswith(".csv"):
        content_type = "text/csv"
    elif lower.endswith((".ppt", ".pptx")):
        content_type = "application/vnd.ms-powerpoint"
    elif lower.endswith((".doc", ".docx")):
        content_type = "application/msword"
    elif lower.endswith((".xls", ".xlsx")):
        content_type = "application/vnd.ms-excel"
    elif lower.endswith(".py"):
        content_type = "text/x-python"
    elif lower.endswith(".js"):
        content_type = "application/javascript"
    elif lower.endswith(".md"):
        content_type = "text/markdown"
    elif lower.endswith((".html", ".htm")):
        content_type = "text/html; charset=utf-8"
    elif lower.endswith(".dxf"):
        content_type = "image/vnd.dxf"
    elif lower.endswith(".dwg"):
        content_type = "image/vnd.dwg"
    else:
        content_type = "no info"
    return content_type

def load_mcp_env():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    mcp_env_path = os.path.join(script_dir, "mcp.env")
    
    with open(mcp_env_path, "r", encoding="utf-8") as f:
        mcp_env = json.load(f)
    return mcp_env

def save_mcp_env(mcp_env):
    script_dir = os.path.dirname(os.path.abspath(__file__))
    mcp_env_path = os.path.join(script_dir, "mcp.env")
    
    with open(mcp_env_path, "w", encoding="utf-8") as f:
        json.dump(mcp_env, f)

# api key to get information in agent
if aws_access_key and aws_secret_key:
    secretsmanager = boto3.client(
        service_name='secretsmanager',
        region_name=bedrock_region,
        aws_access_key_id=aws_access_key,
        aws_secret_access_key=aws_secret_key,
        aws_session_token=aws_session_token,
    )
else:
    secretsmanager = boto3.client(
        service_name='secretsmanager',
        region_name=bedrock_region
    )

# Tavily Search API key: prefer config.json, else Secrets Manager
tavily_key = (config.get("tavily_api_key") or "").strip()
if tavily_key:
    os.environ["TAVILY_API_KEY"] = tavily_key
else:
    try:
        get_tavily_api_secret = secretsmanager.get_secret_value(
            SecretId="tavilyapikey"
        )
        secret = json.loads(get_tavily_api_secret["SecretString"])

        if "tavily_api_key" in secret:
            tavily_key = (secret["tavily_api_key"] or "").strip()

        if tavily_key:
            os.environ["TAVILY_API_KEY"] = tavily_key
            persist_config_updates({"tavily_api_key": tavily_key})
        else:
            logger.info("tavily_key is required.")
    except Exception as e:
        logger.info(f"Tavily credential is required: {e}")
        pass

# Notion API key: prefer config.json, else Secrets Manager
notion_api_key = (config.get("notion_api_key") or "").strip()
if notion_api_key:
    os.environ["NOTION_API_KEY"] = notion_api_key
else:
    try:
        get_notion_api_secret = secretsmanager.get_secret_value(
            SecretId="notionapikey"
        )
        secret = json.loads(get_notion_api_secret["SecretString"])

        if "notion_api_key" in secret:
            notion_api_key = (secret["notion_api_key"] or "").strip()

        if notion_api_key:
            os.environ["NOTION_API_KEY"] = notion_api_key
            persist_config_updates({"notion_api_key": notion_api_key})
        else:
            logger.info("notion_api_key is required.")
    except Exception as e:
        logger.info(f"Notion credential is required: {e}")
        pass

def _load_scrapecreators_api_key(app_config: dict) -> str:
    """Load ScrapeCreators API key from env, config.json, or Secrets Manager.

    Host last30days MCP calls forward this value as env to the remote runtime.
    Process env wins so local overrides work without Secrets Manager.
    """
    key = (os.environ.get("SCRAPECREATORS_API_KEY") or "").strip()
    if key:
        return key

    key = (app_config.get("scrapecreators_api_key") or "").strip()
    if key:
        return key

    try:
        response = secretsmanager.get_secret_value(SecretId="scrapecreatorsapikey")
        secret_data = json.loads(response.get("SecretString") or "{}")
        key = (
            secret_data.get("scrapecreators_api_key")
            or secret_data.get("SCRAPECREATORS_API_KEY")
            or ""
        ).strip()
        if key:
            logger.info("scrapecreators_api_key loaded from Secrets Manager: scrapecreatorsapikey")
            return key
    except Exception as e:
        logger.info(f"Could not load ScrapeCreators secret scrapecreatorsapikey: {e}")
    return ""


scrapecreators_key = _load_scrapecreators_api_key(config)
if scrapecreators_key:
    os.environ["SCRAPECREATORS_API_KEY"] = scrapecreators_key
    if not (os.environ.get("INCLUDE_SOURCES") or "").strip():
        os.environ["INCLUDE_SOURCES"] = (
            "tiktok,instagram,youtube_comments,tiktok_comments,instagram_comments"
        )
    logger.info("scrapecreators_api_key is configured")
else:
    logger.info("scrapecreators_api_key is not set.")


def _load_supadata_api_key(app_config: dict) -> str:
    """Load Supadata API key from env, config.json, or Secrets Manager.

    Host youtube-advisor local scripts and MCP calls use SUPADATA_API_KEY when
    YouTube blocks the caller IP. Process env wins so local overrides work.
    """
    key = (os.environ.get("SUPADATA_API_KEY") or "").strip()
    if key:
        return key

    key = (app_config.get("supadata_api_key") or "").strip()
    if key:
        return key

    try:
        response = secretsmanager.get_secret_value(SecretId="supadataapikey")
        secret_data = json.loads(response.get("SecretString") or "{}")
        key = (
            secret_data.get("supadata_api_key")
            or secret_data.get("SUPADATA_API_KEY")
            or ""
        ).strip()
        if key:
            logger.info("supadata_api_key loaded from Secrets Manager: supadataapikey")
            return key
    except Exception as e:
        logger.info(f"Could not load Supadata secret supadataapikey: {e}")
    return ""


supadata_key = _load_supadata_api_key(config)
if supadata_key:
    os.environ["SUPADATA_API_KEY"] = supadata_key
    logger.info("supadata_api_key is configured")
else:
    logger.info("supadata_api_key is not set.")

# Telegram API key: prefer config.json, else Secrets Manager
telegram_api_key = (config.get("telegram_api_key") or "").strip()
if telegram_api_key:
    os.environ["TELEGRAM_API_KEY"] = telegram_api_key
else:
    try:
        get_telegram_api_secret = secretsmanager.get_secret_value(
            SecretId="telegramapikey"
        )
        secret = json.loads(get_telegram_api_secret["SecretString"])

        if "telegram_api_key" in secret:
            telegram_api_key = (secret["telegram_api_key"] or "").strip()

        if telegram_api_key:
            os.environ["TELEGRAM_API_KEY"] = telegram_api_key
            persist_config_updates({"telegram_api_key": telegram_api_key})
        else:
            logger.info("telegram_api_key is required.")
    except Exception as e:
        logger.info(f"Telegram credential is required: {e}")
        pass

# Discord bot token: prefer config.json, else Secrets Manager
discord_bot_token = (config.get("discord_bot_token") or "").strip()
if discord_bot_token:
    os.environ["DISCORD_BOT_TOKEN"] = discord_bot_token
else:
    try:
        get_discord_secret = secretsmanager.get_secret_value(
            SecretId="discordapikey"
        )
        secret = json.loads(get_discord_secret["SecretString"])

        if "discord_bot_token" in secret:
            discord_bot_token = (secret["discord_bot_token"] or "").strip()

        if discord_bot_token:
            os.environ["DISCORD_BOT_TOKEN"] = discord_bot_token
            persist_config_updates({"discord_bot_token": discord_bot_token})
        else:
            logger.info("discord_bot_token is required.")
    except Exception as e:
        logger.info(f"Discord credential is required: {e}")
        pass

# Slack: prefer config.json; any missing fields are filled from Secrets Manager
slack_bot_token = (config.get("slack_bot_token") or "").strip()
slack_team_id = (config.get("slack_team_id") or "").strip()
slack_token_from_config = bool(slack_bot_token)
slack_team_from_config = bool(slack_team_id)
if slack_bot_token:
    os.environ["SLACK_BOT_TOKEN"] = slack_bot_token
if slack_team_id:
    os.environ["SLACK_TEAM_ID"] = slack_team_id

if not slack_bot_token or not slack_team_id:
    try:
        get_slack_secret = secretsmanager.get_secret_value(
            SecretId="slackapikey"
        )
        secret = json.loads(get_slack_secret["SecretString"])
        if not slack_bot_token:
            slack_bot_token = (secret.get("slack_bot_token") or "").strip()
            if slack_bot_token:
                os.environ["SLACK_BOT_TOKEN"] = slack_bot_token
        if not slack_team_id:
            slack_team_id = (secret.get("slack_team_id") or "").strip()
            if slack_team_id:
                os.environ["SLACK_TEAM_ID"] = slack_team_id
        slack_persist = {}
        if not slack_token_from_config and slack_bot_token:
            slack_persist["slack_bot_token"] = slack_bot_token
        if not slack_team_from_config and slack_team_id:
            slack_persist["slack_team_id"] = slack_team_id
        persist_config_updates(slack_persist)
    except Exception as e:
        logger.info(f"Slack credential is required: {e}")
        pass

def sanitize_data_source_name(name):
    """
    Sanitize a name to comply with AWS Bedrock data source name pattern:
    ([0-9a-zA-Z][_-]?){1,100}
    - Pattern means: alphanumeric, optionally followed by underscore or hyphen, repeated 1-100 times
    - Cannot have consecutive underscores or hyphens
    - Must start with alphanumeric
    """
    import re
    # Remove any characters that are not alphanumeric, underscore, or hyphen
    sanitized = re.sub(r'[^0-9a-zA-Z_-]', '', name)
    
    # Replace consecutive underscores/hyphens with single hyphen
    # This ensures the pattern [0-9a-zA-Z][_-]? is followed correctly
    sanitized = re.sub(r'[_-]{2,}', '-', sanitized)
    
    # Ensure it starts with alphanumeric character
    if sanitized and not sanitized[0].isalnum():
        sanitized = 'ds' + sanitized
    
    # Remove trailing hyphens/underscores (they must be followed by alphanumeric per pattern)
    sanitized = sanitized.rstrip('_-')
    
    # Ensure it's not empty and limit to 100 characters
    if not sanitized:
        sanitized = 'datasource'
    
    # Final validation: ensure it matches the pattern exactly
    pattern = re.compile(r'^([0-9a-zA-Z][_-]?){1,100}$')
    if not pattern.match(sanitized):
        # If still doesn't match, create a safe default name
        # Use project name or create a simple alphanumeric name
        safe_name = re.sub(r'[^0-9a-zA-Z]', '', name.lower())
        if not safe_name:
            safe_name = 'datasource'
        sanitized = safe_name[:100]
    
    return sanitized[:100]

knowledge_base_id = config.get('knowledge_base_id')
data_source_id = config.get('data_source_id')
region = config.get('region', 'us-west-2')
s3_bucket = config.get('s3_bucket', f'storage-for-agent-skills-{accountId}-{region}')
sharing_url = config.get('sharing_url', '')

def update_sharing_url():
    """Look up CloudFront distribution domain for this project and save as sharing_url."""
    try:
        cf_client = boto3.client('cloudfront', region_name=region)
        paginator = cf_client.get_paginator('list_distributions')
        target_origin_id = f"s3-{projectName}"

        for page in paginator.paginate():
            dist_list = page.get('DistributionList', {})
            for dist in dist_list.get('Items', []):
                origins = dist.get('Origins', {}).get('Items', [])
                for origin in origins:
                    if origin['Id'] == target_origin_id and s3_bucket in origin.get('DomainName', ''):
                        domain = dist['DomainName']
                        url = f"https://{domain}"
                        logger.info(f"sharing_url found: {url}")
                        config['sharing_url'] = url
                        with open(config_path, "w", encoding="utf-8") as f:
                            json.dump(config, f, indent=2)
                        return url
        logger.warning(f"CloudFront distribution with origin '{target_origin_id}' not found")
    except Exception:
        err_msg = traceback.format_exc()
        logger.info(f"Failed to look up sharing_url: {err_msg}")
    return ''

if not sharing_url:
    sharing_url = update_sharing_url()

def update_rag_info():
    knowledge_base_id = None
    data_source_id = None
    try: 
        client = boto3.client(
            service_name='bedrock-agent',
            region_name=region
        )

        response = client.list_knowledge_bases(
            maxResults=50
        )
        logger.info(f"(list_knowledge_bases) response: {response}")
        
        knowledge_base_name = config.get("knowledge_base_name") or config.get(
            "projectName", projectName
        )
        if "knowledgeBaseSummaries" in response:
            summaries = response["knowledgeBaseSummaries"]
            for summary in summaries:
                if summary["name"] == knowledge_base_name:
                    knowledge_base_id = summary["knowledgeBaseId"]
                    logger.info(f"knowledge_base_id: {knowledge_base_id}")

        if not knowledge_base_id:
            logger.warning(f"Knowledge Base not found for project: {knowledge_base_name}")
            return knowledge_base_id, data_source_id

        if not s3_bucket:
            logger.warning(f"s3_bucket is not configured, skipping data source lookup")
            return knowledge_base_id, data_source_id

        response = client.list_data_sources(
            knowledgeBaseId=knowledge_base_id,
            maxResults=10
        )        
        logger.info(f"(list_data_sources) response: {response}")
        
        data_source_name = sanitize_data_source_name(s3_bucket)
        summaries = response.get("dataSourceSummaries") or []
        for data_source in summaries:
            logger.info(f"data_source: {data_source}")
            if data_source.get("name") == data_source_name:
                data_source_id = data_source["dataSourceId"]
                logger.info(f"data_source_id: {data_source_id}")
                break
        # Fall back to the first AVAILABLE (or first) data source when names diverge.
        if not data_source_id and summaries:
            preferred = next(
                (
                    ds
                    for ds in summaries
                    if (ds.get("status") or "").upper() == "AVAILABLE"
                ),
                summaries[0],
            )
            data_source_id = preferred.get("dataSourceId")
            logger.warning(
                "data source name mismatch (wanted=%s); using %s (%s)",
                data_source_name,
                preferred.get("name"),
                data_source_id,
            )

        if knowledge_base_id and data_source_id:
            config["knowledge_base_id"] = knowledge_base_id
            config["data_source_id"] = data_source_id
            config["s3_bucket"] = s3_bucket
            config["region"] = region
            config["projectName"] = projectName
            config["accountId"] = accountId
            with open(config_path, "w", encoding="utf-8") as f:
                json.dump(config, f, indent=2)
                f.write("\n")

    except Exception:
        err_msg = traceback.format_exc()
        logger.info(f"error message: {err_msg}")

    return knowledge_base_id, data_source_id

if not knowledge_base_id or not data_source_id:
    knowledge_base_id, data_source_id = update_rag_info()

ACTIVE_INGESTION_STATUSES = ("STARTING", "IN_PROGRESS")


def refresh_rag_ids() -> bool:
    """Refresh in-memory KB/data-source IDs from AWS and persist to config.json."""
    global knowledge_base_id, data_source_id
    kb_id, ds_id = update_rag_info()
    if kb_id and ds_id:
        knowledge_base_id = kb_id
        data_source_id = ds_id
        logger.info(
            "Refreshed RAG ids: knowledge_base_id=%s data_source_id=%s",
            knowledge_base_id,
            data_source_id,
        )
        return True
    logger.error(
        "Failed to refresh RAG ids (knowledge_base_id=%s data_source_id=%s)",
        kb_id,
        ds_id,
    )
    return False


def _is_resource_not_found(exc: Exception) -> bool:
    if isinstance(exc, ClientError):
        return exc.response.get("Error", {}).get("Code") == "ResourceNotFoundException"
    return "ResourceNotFoundException" in type(exc).__name__


def get_active_ingestion_job(*, _retried: bool = False) -> dict | None:
    """Return an in-flight ingestion job if Knowledge Base sync is already running."""
    if not knowledge_base_id or not data_source_id:
        logger.error("knowledge_base_id or data_source_id is not configured")
        if not _retried and refresh_rag_ids():
            return get_active_ingestion_job(_retried=True)
        return None

    try:
        bedrock_client = boto3.client(
            service_name="bedrock-agent",
            region_name=region,
        )
        for status in ACTIVE_INGESTION_STATUSES:
            response = bedrock_client.list_ingestion_jobs(
                knowledgeBaseId=knowledge_base_id,
                dataSourceId=data_source_id,
                filters=[
                    {
                        "attribute": "STATUS",
                        "operator": "EQ",
                        "values": [status],
                    }
                ],
                maxResults=1,
                sortBy={
                    "attribute": "STARTED_AT",
                    "order": "DESCENDING",
                },
            )
            summaries = response.get("ingestionJobSummaries") or []
            if not summaries:
                continue
            job = summaries[0]
            logger.info("Active ingestion job found: %s", job)
            return {
                "ingestion_job_id": job.get("ingestionJobId"),
                "status": job.get("status"),
                "started_at": str(job["startedAt"]) if job.get("startedAt") else None,
            }
        return None
    except Exception as e:
        if not _retried and _is_resource_not_found(e):
            logger.warning(
                "Stale knowledge_base_id/data_source_id (%s / %s); refreshing",
                knowledge_base_id,
                data_source_id,
            )
            if refresh_rag_ids():
                return get_active_ingestion_job(_retried=True)
        logger.error("Error listing ingestion jobs: %s", traceback.format_exc())
        raise


def sync_data_source(*, _retried: bool = False):
    """Start a Knowledge Base ingestion job for the configured data source."""
    if not knowledge_base_id or not data_source_id:
        logger.error("knowledge_base_id or data_source_id is not configured")
        if not _retried and refresh_rag_ids():
            return sync_data_source(_retried=True)
        return None

    try:
        bedrock_client = boto3.client(
            service_name="bedrock-agent",
            region_name=region,
        )
        response = bedrock_client.start_ingestion_job(
            knowledgeBaseId=knowledge_base_id,
            dataSourceId=data_source_id,
        )
        logger.info("(start_ingestion_job) response: %s", response)
        job = response.get("ingestionJob", {})
        return {
            "ingestion_job_id": job.get("ingestionJobId"),
            "status": job.get("status"),
        }
    except Exception as e:
        if not _retried and _is_resource_not_found(e):
            logger.warning(
                "Stale knowledge_base_id/data_source_id (%s / %s); refreshing",
                knowledge_base_id,
                data_source_id,
            )
            if refresh_rag_ids():
                return sync_data_source(_retried=True)
        logger.error("Error syncing data source: %s", traceback.format_exc())
        return None


def _sanitize_s3_user_segment(user_id: str | None) -> str | None:
    """Return a safe single path segment for per-user S3 folders, or None.

    Email logins use the local-part only (``user@domain`` → ``user``).
    """
    if not user_id:
        return None
    segment = str(user_id).strip()
    segment = (
        segment.replace("/", "_").replace("\\", "_").replace("..", "_")
    )
    return segment or None


def docs_s3_prefix(project: str | None = None) -> str:
    """Return S3 key prefix for RAG docs: ``docs/{projectName}``."""
    name = (project or projectName or "").strip().strip("/")
    if not name:
        name = "default"
    return f"docs/{name}"


def upload_to_s3(
    file_bytes: bytes,
    file_name: str,
    user_id: str | None = None,
) -> dict | None:
    """Upload a file to S3 under docs/{projectName}/ (or images/) and return metadata.

    When ``user_id`` is provided, the object key becomes
    ``docs/{projectName}/{user_id}/{file_name}`` so each user has a separate folder.
    """
    if not s3_bucket:
        logger.error("s3_bucket is not configured")
        return None

    try:
        s3_client = boto3.client(service_name="s3", region_name=bedrock_region)
        content_type = get_contents_type(file_name)
        logger.info("content_type: %s", content_type)

        prefix = (
            "images"
            if isinstance(content_type, str) and content_type.startswith("image/")
            else docs_s3_prefix()
        )
        user_segment = _sanitize_s3_user_segment(user_id)
        if user_segment:
            s3_key = f"{prefix}/{user_segment}/{file_name}"
            relative_url_path = f"{prefix}/{parse.quote(user_segment)}/{parse.quote(file_name)}"
        else:
            s3_key = f"{prefix}/{file_name}"
            relative_url_path = f"{prefix}/{parse.quote(file_name)}"
        user_meta = {"content_type": content_type}

        put_params = {
            "Bucket": s3_bucket,
            "Key": s3_key,
            "Metadata": user_meta,
            "Body": file_bytes,
        }
        if content_type and content_type != "no info":
            put_params["ContentType"] = content_type
        if content_type == "application/pdf":
            put_params["ContentDisposition"] = "inline"

        response = s3_client.put_object(**put_params)
        logger.info("upload response: %s", response)

        url = None
        if s3_key:
            url = generate_presigned_get(s3_bucket, s3_key) or (
                f"{sharing_url.rstrip('/')}/{relative_url_path}"
                if sharing_url
                else None
            )

        return {
            "file_name": file_name,
            "s3_key": s3_key,
            "content_type": content_type,
            "url": url,
        }
    except Exception:
        logger.error("Error uploading to S3: %s", traceback.format_exc())
        return None


def _presign_expires_in(requested: int = 3600) -> int:
    """Cap GET expiry by the remaining lifetime of temporary AWS credentials."""
    expires = max(60, int(requested))
    try:
        creds = _s3_client_for_presign()._request_signer._credentials
        expiry = getattr(creds, "_expiry_time", None)
        if expiry is None:
            return expires
        from datetime import datetime, timezone

        if getattr(expiry, "tzinfo", None) is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        remaining = int((expiry - datetime.now(timezone.utc)).total_seconds()) - 30
        if remaining > 0:
            expires = min(expires, remaining)
    except Exception:
        logger.debug("could not read credential expiry for_presign", exc_info=True)
    return max(60, expires)


def generate_presigned_get(
    bucket: str | None,
    key: str | None,
    *,
    expires_in: int = 3600,
    inline: bool = True,
    file_name: str | None = None,
) -> str | None:
    """Return a short-lived S3 GET URL for browser open/download, or None."""
    from urllib.parse import quote

    b = (bucket or "").strip()
    k = (key or "").lstrip("/")
    if not b or not k:
        return None
    name = (
        (file_name or os.path.basename(k) or "download")
        .replace('"', "")
        .replace("\r", "")
        .replace("\n", "")
    )
    ascii_name = name.encode("ascii", "ignore").decode("ascii").strip(" .") or "download"
    disposition = (
        f'inline; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(name)}'
        if inline
        else f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(name)}'
    )
    try:
        client = _s3_client_for_presign()
        params: dict = {
            "Bucket": b,
            "Key": k,
            "ResponseContentDisposition": disposition,
        }
        content_type = get_contents_type(name)
        if content_type and content_type != "no info":
            params["ResponseContentType"] = content_type
        return client.generate_presigned_url(
            ClientMethod="get_object",
            Params=params,
            ExpiresIn=_presign_expires_in(expires_in),
            HttpMethod="GET",
        )
    except Exception:
        logger.warning(
            "presigned GET failed for s3://%s/%s", b, k, exc_info=True
        )
        return None


def generate_presigned_get_for_s3_uri(
    uri: str | None,
    *,
    expires_in: int = 3600,
    inline: bool = True,
) -> str | None:
    """Presign ``s3://bucket/key`` (or return None if not an s3 URI)."""
    if not uri or not isinstance(uri, str):
        return None
    u = uri.strip()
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
    return generate_presigned_get(
        bucket, key, expires_in=expires_in, inline=inline
    )


S3_FILES_SESSION_PREFIX = "agentcore-sessions"

def get_user_documents_dir(user_id: str | None) -> str:
    """Per-user Documents root: ``{SESSION_STORAGE_DIR}/{user_id}/documents``."""
    segment = sanitize_user_path_segment(user_id)
    if not segment:
        segment = "default"
    return os.path.join(SESSION_STORAGE_DIR, segment, "documents")


def ensure_user_documents_dir(user_id: str | None) -> str:
    """Create ``{user}/documents/{docs,markdown,json}`` and return the root."""
    segment = sanitize_user_path_segment(user_id)
    if not segment:
        raise ValueError(
            "Invalid user_id for documents path; expected a plain user id, "
            "not a signed session cookie"
        )
    docs_dir = os.path.join(SESSION_STORAGE_DIR, segment, "documents")
    for name in ("docs", "markdown", "json"):
        os.makedirs(os.path.join(docs_dir, name), exist_ok=True)
    logger.debug("user documents dir ready: %s", docs_dir)
    return docs_dir


def _without_env_proxies():
    """Drop HTTP(S)_PROXY for the block (Cursor agent proxies break local boto3)."""
    saved = {key: os.environ.pop(key, None) for key in _PROXY_ENV_KEYS}
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is not None:
                os.environ[key] = value


def _s3_client_for_presign():
    """S3 client for browser-safe regional, virtual-hosted presigned URLs.

    Global ``*.s3.amazonaws.com`` hosts often 307-redirect to the region
    endpoint; browsers then fail the signed PUT (403/CORS) and our API never
    sees ``/complete``. Prefer virtual-hosted
    ``https://{bucket}.s3.{region}.amazonaws.com/...`` via SigV4 + regional
    endpoint so the browser PUT never follows a TemporaryRedirect.
    """
    from botocore.config import Config

    region = bedrock_region or "us-west-2"
    return boto3.client(
        service_name="s3",
        region_name=region,
        endpoint_url=f"https://s3.{region}.amazonaws.com",
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "virtual"},
        ),
    )

def _session_upload_content_type(file_name: str) -> str:
    """Content-Type for session uploads; never returns ``no info``."""
    content_type = get_contents_type(file_name)
    if content_type == "no info":
        return "application/octet-stream"
    return content_type

DOCUMENTS_S3_PREFIX = "session-uploads"
MAX_DOCUMENTS_DOC_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB


