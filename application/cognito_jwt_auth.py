"""httpx2 Auth that adds the signed-in user's Cognito ID token as a Bearer header.

Used for MCP runtimes whose inbound auth is CUSTOM_JWT (use-vault,
agentic-work-context). The token is
read per request so a refreshed token applies without rebuilding the MCP client.
"""

from __future__ import annotations

import importlib

import httpx2

_UNSET_USER_IDS = {"", "agent", "default"}


def _usable(user_id: str | None) -> str:
    uid = (user_id or "").strip()
    return "" if uid.lower() in _UNSET_USER_IDS else uid


def _session_user_id(explicit: str | None) -> str:
    """Explicit id, else the session user the chat host bound for this request."""
    uid = _usable(explicit)
    if uid:
        return uid
    for name in ("identity_tool_interceptor", "application.identity_tool_interceptor"):
        try:
            mod = importlib.import_module(name)
        except ImportError:
            continue
        uid = _usable(getattr(mod, "get_current_user_id", lambda: "")())
        if uid:
            return uid
    for name in ("chat", "application.chat"):
        try:
            mod = importlib.import_module(name)
        except ImportError:
            continue
        uid = _usable(getattr(mod, "user_id", None))
        if uid:
            return uid
    return ""


class CognitoJwtAuth(httpx2.Auth):
    def __init__(self, user_id: str | None = None):
        self.user_id = (user_id or "").strip() or None

    def auth_flow(self, request: httpx2.Request):
        try:
            from application import cognito_auth
        except ImportError:
            import cognito_auth  # type: ignore

        uid = _session_user_id(self.user_id)
        token = cognito_auth.get_id_token(uid) if uid else ""
        if not token:
            raise RuntimeError("Cognito sign-in required for this MCP")
        request.headers["Authorization"] = f"Bearer {token}"
        yield request
