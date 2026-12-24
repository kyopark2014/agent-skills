"""MCP Apps host helpers: cache ui:// HTML and proxy tool calls for the web UI."""
from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from typing import Any

logger = logging.getLogger("mcp_apps_host")

# tool_name -> app descriptor
_APP_BY_TOOL: dict[str, dict[str, Any]] = {}

# Servers whose ui:// resources the web host reads via GET /api/mcp-apps/resource
# (HTML is not inlined into every tool result).
HOST_FETCHED_SERVERS = frozenset(
    {"korea-weather", "youtube-advisor", "notion-remote", "use-vault", "excalidraw"}
)

# Names an MCP server declares for itself, as older stored mcpApp payloads carried them.
_SERVER_ALIASES = {
    "weather": "korea-weather",
}

NOTION_IFRAME_TOOLS = frozenset(
    {
        "notion-search",
        "notion-fetch",
        "notion-list-recent-pages",
        "notion-list-favorite-pages",
        "notion-list-private-pages",
        "notion-list-shared-pages",
    }
)

# korea-weather (AgentCore Runtime): chart UI refresh tools.
WEATHER_IFRAME_TOOLS = frozenset(
    {
        "get_weather",
        "get_short_term_forecast",
        "get_metropolitan_weather",
        "recall_home_location",
    }
)

# youtube-advisor (AgentCore Runtime): transcript viewer refresh tools.
YOUTUBE_ADVISOR_IFRAME_TOOLS = frozenset(
    {
        "get_transcript",
    }
)

# use-vault (ob-note): read tools + in-app Save (vault_write). Other mutations stay agent-only.
VAULT_IFRAME_TOOLS = frozenset(
    {
        "vault_tree",
        "vault_list",
        "vault_read",
        "vault_search",
        "vault_graph",
        "vault_backlinks",
        "vault_asset",
        "vault_render",
        "vault_write",
    }
)

EXCALIDRAW_IFRAME_TOOLS = frozenset(
    {
        "export_to_excalidraw",
        "save_checkpoint",
        "read_checkpoint",
    }
)
EXCALIDRAW_MCP_URL = "https://mcp.excalidraw.com/mcp"

_REMOTE_OAUTH_MCPS: dict[str, tuple[str, frozenset[str]]] = {
    "notion-remote": ("notion_auth", NOTION_IFRAME_TOOLS),
}
# Servers reached with local AWS credentials / ECS task role (SigV4).
# use-vault authenticates with the user's Cognito ID token; the runtime no longer
# signs vault calls with the shared HMAC.
_IAM_MCPS: dict[str, frozenset[str]] = {
    "use-vault": VAULT_IFRAME_TOOLS,
    "korea-weather": WEATHER_IFRAME_TOOLS,
    "youtube-advisor": YOUTUBE_ADVISOR_IFRAME_TOOLS,
}
_PUBLIC_HTTP_MCPS: dict[str, tuple[str, frozenset[str]]] = {
    "excalidraw": (EXCALIDRAW_MCP_URL, EXCALIDRAW_IFRAME_TOOLS),
}
_ALLOWED_TOOLS: dict[str, frozenset[str]] = {
    **{k: v[1] for k, v in _REMOTE_OAUTH_MCPS.items()},
    **_IAM_MCPS,
    **{k: v[1] for k, v in _PUBLIC_HTTP_MCPS.items()},
}


def resolve_vault_actor_id(user_id: str | None) -> str:
    """Account id for use-vault ``actor_id`` (ob-note vault owner).

    Prefer ``use_vault_actor_id`` when the local login id (e.g. ``admin``) is not
    the same as the Google email that owns the vault on the ob-note server.
    """
    try:
        from application import utils

        cfg = utils.load_config() or {}
    except Exception:
        cfg = {}
    override = (
        (cfg.get("use_vault_actor_id") if isinstance(cfg, dict) else None)
        or os.environ.get("use_vault_actor_id")
        or os.environ.get("USE_VAULT_ACTOR_ID")
        or ""
    ).strip()
    if override:
        return override
    return (user_id or "").strip() or "default"


_youtube_app_emitted = False


def clear() -> None:
    global _youtube_app_emitted
    _APP_BY_TOOL.clear()
    _youtube_app_emitted = False


def bare_tool_name(tool_name: str | None) -> str | None:
    """Strip MCP fleet/server prefixes: ``korea-weather___get_weather`` → ``get_weather``."""
    if not tool_name:
        return None
    name = str(tool_name).strip()
    if not name:
        return None
    for sep in ("___", "__"):
        if sep in name:
            return name.split(sep, 1)[-1] or name
    # Single ``_`` only when the left side is a known MCP server key
    # (tool names like ``get_short_term_forecast`` must stay intact).
    known = {normalize_server(s) for s in (*HOST_FETCHED_SERVERS, *_ALLOWED_TOOLS)}
    known.update(_ALLOWED_TOOLS)
    known.update(HOST_FETCHED_SERVERS)
    for server in known:
        prefix = f"{server}_"
        if name.startswith(prefix) and len(name) > len(prefix):
            return name[len(prefix) :]
    if "_" in name:
        left, right = name.split("_", 1)
        if normalize_server(left) in known and right:
            return right
    return name


def register_tool_app(
    tool_name: str,
    *,
    resource_uri: str,
    html: str | None = None,
    mcp_server: str | None = None,
    csp: dict[str, Any] | None = None,
    mime_type: str | None = None,
) -> None:
    if not tool_name or not resource_uri:
        return
    server = normalize_server(mcp_server) if mcp_server else None
    if not html and (server or "") not in HOST_FETCHED_SERVERS:
        return
    bare = bare_tool_name(tool_name) or tool_name
    descriptor = {
        "resourceUri": resource_uri,
        "html": html,
        "mcpServer": server or mcp_server,
        "csp": csp or {},
        "mimeType": mime_type or "text/html;profile=mcp-app",
        # Iframe call-tool allowlists use the unprefixed MCP tool name.
        "tool": bare,
    }
    aliases = {tool_name, bare}
    if server:
        aliases.add(f"{server}___{bare}")
        aliases.add(f"{server}_{bare}")
    for key in aliases:
        if key:
            _APP_BY_TOOL[key] = descriptor
    logger.info(
        "Registered MCP App UI for tool=%s uri=%s html_len=%s aliases=%s",
        bare,
        resource_uri,
        len(html or ""),
        sorted(aliases),
    )


def get_tool_app(tool_name: str | None) -> dict[str, Any] | None:
    if not tool_name:
        return None
    hit = _APP_BY_TOOL.get(tool_name)
    if hit:
        return hit
    bare = bare_tool_name(tool_name)
    if bare and bare != tool_name:
        return _APP_BY_TOOL.get(bare)
    return None


# use-vault MCP App viewer switches on structuredContent.kind.
_VAULT_TOOL_KIND = {
    "vault_search": "search",
    "vault_read": "note",
    "vault_list": "list",
    "vault_tree": "tree",
    "vault_graph": "graph",
    "vault_backlinks": "backlinks",
}


def _merge_tool_input_fields(
    out: dict[str, Any], tool_input: dict[str, Any] | None
) -> dict[str, Any]:
    """Fill path/title/query from the tool call args when the result body omitted them."""
    if not isinstance(tool_input, dict):
        return out
    path = tool_input.get("path")
    if isinstance(path, str) and path.strip() and not out.get("path"):
        cleaned = path.strip()
        out["path"] = cleaned
        if not out.get("title"):
            out["title"] = cleaned.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    query = tool_input.get("query")
    if isinstance(query, str) and query.strip() and not out.get("query"):
        out["query"] = query.strip()
    prefix = tool_input.get("prefix")
    if isinstance(prefix, str) and not out.get("prefix") and "prefix" in tool_input:
        out["prefix"] = prefix
    return out


def extract_structured_content(
    artifact: Any,
    tool_result_text: str,
    tool_name: str | None = None,
    tool_input: dict[str, Any] | None = None,
) -> Any:
    """Build UI ``structuredContent`` from ToolMessage artifact and/or text.

    Remote MCP over AgentCore sometimes omits ``ToolMessage.artifact``. The vault
    viewer then parses content JSON; if that JSON is truncated it has no ``kind``
    and shows an empty state. Recover kind from the tool name when needed, and
    slim large note bodies so mcpApp fits in the SSE/srcdoc path.
    """
    import json
    import re

    structured: Any = None
    if isinstance(artifact, dict):
        structured = artifact.get("structured_content") or artifact.get(
            "structuredContent"
        )

    parsed: dict[str, Any] | None = None
    if isinstance(structured, dict):
        parsed = dict(structured)
    elif isinstance(tool_result_text, str):
        stripped = tool_result_text.strip()
        if stripped.startswith("{"):
            try:
                value = json.loads(stripped)
            except json.JSONDecodeError:
                value = None
            if isinstance(value, dict):
                parsed = value
            else:
                salvaged: dict[str, Any] = {}
                for key in ("path", "title", "query", "prefix"):
                    m = re.search(
                        rf'"{key}"\s*:\s*"((?:\\.|[^"\\])*)"', stripped
                    )
                    if m:
                        try:
                            salvaged[key] = json.loads(f'"{m.group(1)}"')
                        except json.JSONDecodeError:
                            salvaged[key] = m.group(1)
                m = re.search(r'"content"\s*:\s*"((?:\\.|[^"\\]){0,800})', stripped)
                if m:
                    try:
                        salvaged["content"] = json.loads(f'"{m.group(1)}"')
                    except json.JSONDecodeError:
                        salvaged["content"] = m.group(1)
                if salvaged:
                    parsed = salvaged

    kind = None
    if isinstance(parsed, dict):
        kind = parsed.get("kind")
    if not kind:
        kind = _VAULT_TOOL_KIND.get((tool_name or "").strip())

    if not isinstance(parsed, dict):
        out = {"ok": True, "kind": kind} if kind else structured
        if isinstance(out, dict):
            return _merge_tool_input_fields(out, tool_input)
        return out

    if parsed.get("ok") is False:
        return parsed

    out = {**parsed, "ok": parsed.get("ok", True)}
    if kind:
        out["kind"] = kind
    out.pop("content_html", None)
    if out.get("kind") == "note" and isinstance(out.get("content"), str):
        content = out["content"]
        if len(content) > 2000:
            out["content"] = content[:2000]
    return _merge_tool_input_fields(out, tool_input)


def build_app_payload(
    tool_name: str | None,
    tool_result_text: str,
    structured_content: Any = None,
    tool_input: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    global _youtube_app_emitted
    bare = bare_tool_name(tool_name) or (tool_name or "")
    if bare in {"show_translation_blocks", "render_transcript"}:
        return None
    app = get_tool_app(tool_name)
    if not app:
        return None
    if bare == "get_transcript" or normalize_server(app.get("mcpServer")) == "youtube-advisor":
        if _youtube_app_emitted:
            return None
        _youtube_app_emitted = True
    import json

    # Always try to produce a kind-bearing structuredContent for vault tools.
    structured_content = extract_structured_content(
        {"structured_content": structured_content}
        if structured_content is not None
        else None,
        tool_result_text,
        tool_name,
        tool_input,
    )
    # Prefer structuredContent for the iframe. Do not also embed the full model
    # text (vault_read notes can be 50KB+); duplicating it in SSE/srcdoc makes
    # the vault viewer fall back to an empty state.
    if isinstance(structured_content, dict) and structured_content.get("kind"):
        stub: dict[str, Any] = {"ok": True}
        for key in ("ok", "kind", "path", "query", "prefix"):
            if key in structured_content:
                stub[key] = structured_content[key]
        tool_result: dict[str, Any] = {
            "content": [{"type": "text", "text": json.dumps(stub, ensure_ascii=False)}],
            "structuredContent": structured_content,
        }
    elif structured_content is not None:
        tool_result = {
            "content": [{"type": "text", "text": tool_result_text}],
            "structuredContent": structured_content,
        }
    else:
        tool_result = {
            "content": [{"type": "text", "text": tool_result_text}],
        }
    payload: dict[str, Any] = {**app, "toolResult": tool_result}
    if normalize_server(payload.get("mcpServer")) in HOST_FETCHED_SERVERS:
        # The web host reads the ui:// resource itself (and applies its _meta.ui.csp).
        payload.pop("html", None)
        payload.pop("csp", None)
    if isinstance(tool_input, dict):
        payload["toolInput"] = tool_input
    return payload


def extract_ui_resource_uri(tool_metadata: dict[str, Any] | None) -> str | None:
    """Read `_meta.ui.resourceUri` from LangChain MCP tool metadata."""
    if not isinstance(tool_metadata, dict):
        return None
    mcp = tool_metadata.get("mcp")
    if not isinstance(mcp, dict):
        return None
    tool_meta = mcp.get("tool")
    if not isinstance(tool_meta, dict):
        return None
    meta = tool_meta.get("_meta")
    if not isinstance(meta, dict):
        return None
    ui = meta.get("ui")
    if isinstance(ui, dict):
        uri = ui.get("resourceUri")
        if isinstance(uri, str) and uri.startswith("ui://"):
            return uri
    legacy = meta.get("ui/resourceUri")
    if isinstance(legacy, str) and legacy.startswith("ui://"):
        return legacy
    return None


def is_app_only_tool(tool_metadata: dict[str, Any] | None) -> bool:
    """True when a tool is meant for the MCP App iframe only."""
    if not isinstance(tool_metadata, dict):
        return False
    mcp = tool_metadata.get("mcp")
    tool_meta = mcp.get("tool") if isinstance(mcp, dict) else None
    meta = tool_meta.get("_meta") if isinstance(tool_meta, dict) else None
    ui = meta.get("ui") if isinstance(meta, dict) else None
    visibility = ui.get("visibility") if isinstance(ui, dict) else None
    return isinstance(visibility, list) and bool(visibility) and "model" not in visibility


def extract_mcp_server_name(tool_metadata: dict[str, Any] | None) -> str | None:
    if not isinstance(tool_metadata, dict):
        return None
    mcp = tool_metadata.get("mcp")
    if not isinstance(mcp, dict):
        return None
    server = mcp.get("server")
    if isinstance(server, dict):
        name = server.get("name")
        if isinstance(name, str) and name.strip():
            return name.strip()
    return None


def _resource_text_and_meta(contents: Any) -> tuple[str | None, dict[str, Any]]:
    items = contents if isinstance(contents, list) else [contents]
    for item in items:
        text = getattr(item, "text", None)
        if text is None and isinstance(item, dict):
            text = item.get("text")
        if not isinstance(text, str) or not text:
            continue
        meta = getattr(item, "meta", None)
        if meta is None and isinstance(item, dict):
            meta = item.get("meta")
        mime = getattr(item, "mime_type", None) or getattr(item, "mimeType", None)
        if mime is None and isinstance(item, dict):
            mime = item.get("mime_type") or item.get("mimeType")
        csp = None
        if isinstance(meta, dict):
            ui = meta.get("ui")
            if isinstance(ui, dict):
                csp = ui.get("csp")
        return text, {"csp": csp or {}, "mimeType": mime}
    return None, {}


async def cache_apps_from_adapter(
    adapter: Any,
    tools: list[Any],
    *,
    fallback_server_name: str | None = None,
) -> int:
    """Read ui:// resources for tools that declare MCP Apps metadata."""
    registered = 0
    client = getattr(adapter, "_client", None)
    if client is None or not hasattr(client, "read_resource"):
        logger.warning("MCP adapter has no resource client; skipping Apps cache")
        return 0

    # Group tools by resource URI: several tools usually share one UI (e.g. the three
    # korea-weather tools all use ui://korea-weather/weather.html), so read each URI once.
    by_uri: dict[str, list[tuple[Any, dict[str, Any]]]] = {}
    for tool in tools:
        metadata = getattr(tool, "metadata", None) or {}
        uri = extract_ui_resource_uri(metadata)
        if not uri:
            continue
        if normalize_server(fallback_server_name) in HOST_FETCHED_SERVERS:
            register_tool_app(
                tool.name,
                resource_uri=uri,
                mcp_server=normalize_server(fallback_server_name),
            )
            registered += 1
            continue
        by_uri.setdefault(uri, []).append((tool, metadata))

    if not by_uri:
        return registered

    async def _read(uri: str) -> Any:
        return await client.read_resource(uri)

    uris = list(by_uri)
    # Distinct URIs are read concurrently; wall time is the slowest read, not the sum.
    results = await asyncio.gather(*(_read(u) for u in uris), return_exceptions=True)

    for uri, contents in zip(uris, results):
        group = by_uri[uri]
        if isinstance(contents, BaseException):
            for tool, _ in group:
                logger.error("Failed to cache MCP App UI for %s: %s", tool.name, contents)
            continue
        try:
            html, extra = _resource_text_and_meta(contents)
        except Exception as exc:
            for tool, _ in group:
                logger.error("Failed to cache MCP App UI for %s: %s", tool.name, exc)
            continue
        if not html:
            for tool, _ in group:
                logger.warning("Empty UI resource for %s (%s)", tool.name, uri)
            continue
        for tool, metadata in group:
            try:
                register_tool_app(
                    tool.name,
                    resource_uri=uri,
                    html=html,
                    # The host proxy routes by the MCP *config key* ("canva", "notion-remote",
                    # "weather"). The server's self-declared name ("Canva MCP Server") is only
                    # a fallback: it is not unique or stable and the proxy would not know it.
                    mcp_server=fallback_server_name or extract_mcp_server_name(metadata),
                    csp=extra.get("csp"),
                    mime_type=extra.get("mimeType"),
                )
                registered += 1
            except Exception as exc:
                logger.error("Failed to cache MCP App UI for %s: %s", tool.name, exc)
    return registered


def normalize_server(name: str | None) -> str:
    """Canonical server key (lower-case, declared-name aliases resolved)."""
    server = (name or "").strip().lower()
    return _SERVER_ALIASES.get(server, server)


def _merged_mcp_config() -> dict[str, Any]:
    from application import mcp_config

    cfg = mcp_config.config if isinstance(getattr(mcp_config, "config", None), dict) else {}
    try:
        from application import utils

        loaded = utils.load_config() or {}
        if isinstance(loaded, dict):
            cfg = {**cfg, **loaded}
    except Exception:
        pass
    return cfg if isinstance(cfg, dict) else {}


def _use_vault_endpoint() -> tuple[str, str]:
    """``(streamable-http URL, region)`` for the use-vault AgentCore Runtime."""
    from application import mcp_config

    cfg = _merged_mcp_config()
    region = (
        cfg.get("use_vault_mcp_region")
        or cfg.get("region")
        or os.environ.get("AWS_REGION")
        or "us-west-2"
    )
    url = (mcp_config.get_use_vault_mcp_url() or "").strip()
    if not url:
        raise ValueError(
            "use-vault MCP runtime was not found (set use_vault_mcp_url / use_vault_mcp_runtime_arn)"
        )
    return url, str(region)


def _youtube_advisor_endpoint() -> tuple[str, str]:
    """``(streamable-http URL, region)`` for the youtube-advisor AgentCore Runtime."""
    from application import mcp_config

    cfg = _merged_mcp_config()
    region = (
        cfg.get("youtube_advisor_mcp_region")
        or cfg.get("region")
        or os.environ.get("AWS_REGION")
        or "us-west-2"
    )
    url = (mcp_config.get_youtube_advisor_mcp_url() or "").strip()
    if not url:
        raise ValueError(
            "youtube-advisor MCP runtime was not found "
            "(set youtube_advisor_mcp_url / youtube_advisor_mcp_runtime_arn)"
        )
    return url, str(region)


def _korea_weather_endpoint() -> tuple[str, str]:
    """``(streamable-http URL, region)`` for the korea-weather AgentCore Runtime."""
    from application import mcp_config

    cfg = _merged_mcp_config()
    region = (
        cfg.get("korea_weather_mcp_region")
        or cfg.get("region")
        or os.environ.get("AWS_REGION")
        or "us-west-2"
    )
    url = (mcp_config.get_korea_weather_mcp_url() or "").strip()
    if not url:
        raise ValueError(
            "korea-weather MCP runtime was not found "
            "(set korea_weather_mcp_url / korea_weather_mcp_runtime_arn)"
        )
    return url, str(region)


@asynccontextmanager
async def remote_session(server: str, user_id: str | None):
    """Open an MCP ClientSession to a hosted MCP for iframe resource/tool proxying."""
    import asyncio
    import importlib

    if (
        server not in _REMOTE_OAUTH_MCPS
        and server not in _IAM_MCPS
        and server not in _PUBLIC_HTTP_MCPS
    ):
        raise ValueError(f"No remote MCP session for server: {server}")
    if not user_id:
        raise ValueError("Sign in required")

    import mcp
    from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

    if server in _PUBLIC_HTTP_MCPS:
        url, _allowed = _PUBLIC_HTTP_MCPS[server]
        http = create_mcp_http_client(timeout=None)
        async with http:
            async with streamable_http_client(url, http_client=http) as streams:
                async with mcp.ClientSession(streams[0], streams[1]) as session:
                    await session.initialize()
                    yield session
        return

    if server in _IAM_MCPS:
        from application import agentcore_sigv4_auth

        if server == "korea-weather":
            url, region = await asyncio.to_thread(_korea_weather_endpoint)
        elif server == "youtube-advisor":
            url, region = await asyncio.to_thread(_youtube_advisor_endpoint)
        else:
            url, region = await asyncio.to_thread(_use_vault_endpoint)
        auth = agentcore_sigv4_auth.AgentCoreSigV4Auth(region)
        if server == "use-vault":
            from application import cognito_jwt_auth

            # use-vault's runtime is CUSTOM_JWT; iframe / resource calls never go
            # through the agent tool loop, so attach the user's Cognito ID token here.
            auth = cognito_jwt_auth.CognitoJwtAuth(user_id=user_id)
        http = create_mcp_http_client(
            auth=auth,
            timeout=None,
        )
        async with http:
            async with streamable_http_client(url, http_client=http) as streams:
                async with mcp.ClientSession(streams[0], streams[1]) as session:
                    await session.initialize()
                    yield session
        return

    module_name, _allowed = _REMOTE_OAUTH_MCPS[server]
    try:
        auth = importlib.import_module(f"application.{module_name}")
    except ImportError:
        auth = importlib.import_module(module_name)

    token = await asyncio.to_thread(auth.get_access_token, user_id)
    if not token:
        raise ValueError(f"{server} is not connected. Connect it from the MCP menu.")

    http = create_mcp_http_client(headers={"Authorization": f"Bearer {token}"})
    async with http:
        async with streamable_http_client(auth.PROVIDER.mcp_url, http_client=http) as streams:
            async with mcp.ClientSession(streams[0], streams[1]) as session:
                await session.initialize()
                yield session


async def _call_remote_tool(
    server: str,
    user_id: str | None,
    tool_name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    allowed = _ALLOWED_TOOLS[server]
    if tool_name not in allowed:
        raise ValueError(f"{server} tool not allowed from MCP Apps: {tool_name}")
    if not user_id:
        raise ValueError("Sign in required")
    if server == "use-vault":
        # Iframe is untrusted: always act as the signed-in / configured vault owner.
        arguments = {**arguments, "actor_id": resolve_vault_actor_id(user_id)}
    async with remote_session(server, user_id) as session:
        result = await session.call_tool(tool_name, arguments)
    # Keep structuredContent / image blocks / _meta for MCP Apps UIs.
    return result.model_dump(by_alias=True, exclude_none=True, mode="json")


async def call_mcp_tool(
    mcp_server: str,
    tool_name: str,
    arguments: dict[str, Any] | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    """Call one MCP tool (iframe refresh / in-app actions)."""
    from fastmcp import Client as FastMCPClient
    from langchain.mcp import MCPAdapter
    from mcp.client import advertise as mcp_advertise

    from application import mcp_config

    arguments = arguments or {}
    server = normalize_server(mcp_server)
    name = (tool_name or "").strip()

    if server in _ALLOWED_TOOLS:
        return await _call_remote_tool(server, user_id, name, arguments)

    config = mcp_config.load_config(mcp_server)
    if not config or "mcpServers" not in config:
        raise ValueError(f"Unknown MCP server: {mcp_server}")

    servers = config["mcpServers"]
    if mcp_server in servers:
        server_params = {mcp_server: servers[mcp_server]}
    else:
        first_key = next(iter(servers))
        server_params = {first_key: servers[first_key]}
        mcp_server = first_key

    # Convert streamable_http auth_type into MCPAdapter auth (e.g. SigV4).
    try:
        from application import langgraph_agent

        converted = langgraph_agent.load_multiple_mcp_server_parameters(
            {"mcpServers": server_params}
        )
        if converted:
            server_params = converted
    except Exception as exc:
        logger.warning("MCP params conversion skipped: %s", exc)

    # Same capability as chat.py: this host renders MCP Apps.
    mcp_client = FastMCPClient(
        {"mcpServers": server_params},
        extensions=[
            mcp_advertise(
                "io.modelcontextprotocol/ui",
                {"mimeTypes": ["text/html;profile=mcp-app"]},
            )
        ],
    )
    async with MCPAdapter(mcp_client) as adapter:
        tools = await adapter.list_tools()
        match = next((t for t in tools if t.name == tool_name), None)
        if match is None:
            raise ValueError(f"Tool not found: {tool_name}")
        result = await match.ainvoke(arguments or {})
        text = normalize_tool_result_text(result)
        return {
            "content": [{"type": "text", "text": text}],
            "isError": False,
        }


def normalize_tool_result_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        if content.get("type") == "text" and isinstance(content.get("text"), str):
            return content["text"]
        import json

        try:
            return json.dumps(content, ensure_ascii=False)
        except Exception:
            return str(content)
    if isinstance(content, list):
        texts: list[str] = []
        for block in content:
            if isinstance(block, str):
                texts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                texts.append(str(block.get("text", "")))
            elif hasattr(block, "text"):
                texts.append(str(getattr(block, "text") or ""))
            else:
                texts.append(str(block))
        return "\n".join(t for t in texts if t)
    return str(content)
