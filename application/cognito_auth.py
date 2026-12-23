"""Cognito (Google federation) login + per-user ID token for the JWT MCP runtimes.

Uses agentic-work's user pool (``cognito_*`` in config.json). Flow (Authorization
Code + PKCE, public app client, no secret):
  /api/session/cognito/login    -> redirect to the Cognito Hosted UI (Google)
  /api/session/cognito/callback -> exchange code, verify the ID token (JWKS), start
                                   the session and keep the tokens per user.

The Cognito *ID token* (it carries ``email``) is what use-vault authenticates with.
Tokens are stored under ``{SESSION_STORAGE_DIR}/{user}/cognito_oauth.json`` (0600).
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional

import jwt  # PyJWT[crypto]

try:
    from application import utils
except ImportError:  # pragma: no cover
    import utils  # type: ignore

logger = logging.getLogger("cognito_auth")

TOKEN_FILE = "cognito_oauth.json"
PENDING_DIR = "_cognito_login"
PENDING_MAX_AGE_SECONDS = 600
EXPIRY_SKEW_SECONDS = 120
SCOPES = "openid email profile"

_jwks_clients: dict[str, jwt.PyJWKClient] = {}


def _cfg() -> dict[str, Any]:
    cfg = utils.load_config()
    return {
        "pool": (cfg.get("cognito_user_pool_id") or "").strip(),
        "region": (cfg.get("cognito_region") or cfg.get("region") or "us-west-2").strip(),
        "domain": (cfg.get("cognito_domain") or "").strip().removeprefix("https://").rstrip("/"),
        "client_id": (cfg.get("cognito_client_id") or "").strip(),
    }


def is_configured() -> bool:
    c = _cfg()
    return bool(c["pool"] and c["domain"] and c["client_id"])


def issuer() -> str:
    c = _cfg()
    return f"https://cognito-idp.{c['region']}.amazonaws.com/{c['pool']}"


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


# ---------------------------------------------------------------- storage
def _write_json(path: str, data: dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{secrets.token_hex(4)}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _read_json(path: str) -> Optional[dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _token_path(user_id: str) -> Optional[str]:
    segment = utils.sanitize_user_path_segment(user_id)
    if not segment:
        return None
    return os.path.join(utils.SESSION_STORAGE_DIR, segment, TOKEN_FILE)


def _pending_path(state: str) -> str:
    safe = "".join(ch for ch in state if ch.isalnum() or ch in "-_")
    return os.path.join(utils.SESSION_STORAGE_DIR, PENDING_DIR, f"{safe}.json")


# ---------------------------------------------------------------- login
def build_login_url(redirect_uri: str) -> str:
    """Create PKCE state and return the Cognito Hosted UI URL (Google only)."""
    c = _cfg()
    state = secrets.token_urlsafe(32)
    verifier = _b64url(secrets.token_bytes(48))
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    _write_json(
        _pending_path(state),
        {"verifier": verifier, "redirect_uri": redirect_uri, "created_at": time.time()},
    )
    query = urllib.parse.urlencode(
        {
            "response_type": "code",
            "client_id": c["client_id"],
            "redirect_uri": redirect_uri,
            "scope": SCOPES,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "identity_provider": "Google",
        }
    )
    return f"https://{c['domain']}/oauth2/authorize?{query}"


def build_logout_url(logout_uri: str) -> str:
    """Hosted UI /logout URL: ends the Cognito session so the next login can pick
    another Google account. ``logout_uri`` must be a registered app-client LogoutURL."""
    c = _cfg()
    query = urllib.parse.urlencode({"client_id": c["client_id"], "logout_uri": logout_uri})
    return f"https://{c['domain']}/logout?{query}"


def _token_request(fields: dict[str, str]) -> dict[str, Any]:
    c = _cfg()
    req = urllib.request.Request(
        f"https://{c['domain']}/oauth2/token",
        data=urllib.parse.urlencode(fields).encode("utf-8"),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        raise ValueError(f"Cognito token request failed ({e.code}): {body}") from e
    except Exception as e:
        raise ValueError(f"Cognito token request failed: {e}") from e


def verify_id_token(id_token: str) -> dict[str, Any]:
    c = _cfg()
    iss = issuer()
    client = _jwks_clients.get(iss)
    if client is None:
        client = jwt.PyJWKClient(f"{iss}/.well-known/jwks.json")
        _jwks_clients[iss] = client
    key = client.get_signing_key_from_jwt(id_token).key
    try:
        claims = jwt.decode(
            id_token,
            key,
            algorithms=["RS256"],
            audience=c["client_id"],
            issuer=iss,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
    except jwt.PyJWTError as e:
        raise ValueError(f"Invalid Cognito ID token: {e}") from e
    if claims.get("token_use") != "id":
        raise ValueError("Not an ID token")
    if not (claims.get("email") or "").strip():
        raise ValueError("Token does not contain email")
    if claims.get("email_verified") in ("false", False):
        raise ValueError("Email is not verified")
    return claims


def _record(tokens: dict[str, Any], previous: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    return {
        "access_token": tokens.get("access_token", ""),
        "id_token": tokens.get("id_token", ""),
        # Refresh grants do not return a new refresh token; keep the old one.
        "refresh_token": tokens.get("refresh_token")
        or (previous or {}).get("refresh_token", ""),
        "expires_at": int(time.time()) + int(tokens.get("expires_in") or 3600),
    }


def finish_login(state: str, code: str) -> dict[str, Any]:
    """Complete the callback. Returns verified ID-token claims (email, name, ...)."""
    path = _pending_path(state)
    pending = _read_json(path)
    try:
        os.remove(path)  # single use
    except OSError:
        pass
    if not pending or time.time() - float(pending.get("created_at", 0)) > PENDING_MAX_AGE_SECONDS:
        raise ValueError("Unknown or expired login state")
    tokens = _token_request(
        {
            "grant_type": "authorization_code",
            "client_id": _cfg()["client_id"],
            "code": code,
            "redirect_uri": pending["redirect_uri"],
            "code_verifier": pending["verifier"],
        }
    )
    claims = verify_id_token(tokens.get("id_token", ""))
    email = claims["email"].strip().lower()
    token_path = _token_path(email)
    if not token_path:
        raise ValueError("Invalid user id")
    _write_json(token_path, _record(tokens))
    return claims


def _fresh_record(user_id: str) -> Optional[dict[str, Any]]:
    """The user's token record, refreshed when near expiry (None if none)."""
    if not is_configured() or not user_id:
        return None
    path = _token_path(user_id)
    record = _read_json(path) if path else None
    if not record:
        return None
    if record.get("expires_at", 0) - EXPIRY_SKEW_SECONDS > time.time():
        return record
    refresh = record.get("refresh_token")
    if not refresh:
        return None
    try:
        tokens = _token_request(
            {
                "grant_type": "refresh_token",
                "client_id": _cfg()["client_id"],
                "refresh_token": refresh,
            }
        )
    except ValueError as e:
        logger.warning("cognito refresh failed for %s: %s", user_id, e)
        return None
    record = _record(tokens, record)
    _write_json(path, record)
    return record


def get_id_token(user_id: str) -> str:
    """Fresh Cognito ID token for ``user_id`` ("" when the user has no Cognito session,
    e.g. local bypass login)."""
    return (_fresh_record(user_id) or {}).get("id_token", "")


def clear(user_id: str) -> None:
    path = _token_path(user_id)
    try:
        if path and os.path.isfile(path):
            os.remove(path)
    except OSError:
        logger.exception("cognito token delete failed")
