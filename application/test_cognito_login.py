"""Cognito (Google federation) login: PKCE state, ID-token verification, per-user tokens."""

from __future__ import annotations

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from application import cognito_auth

POOL, REGION, CLIENT = "us-west-2_TEST", "us-west-2", "client-a"
ISS = f"https://cognito-idp.{REGION}.amazonaws.com/{POOL}"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class _Signing:
    key = KEY.public_key()


class _FakeJwks:
    def get_signing_key_from_jwt(self, _t):
        return _Signing()


def _id_token(**over):
    now = int(time.time())
    claims = {
        "iss": ISS, "aud": CLIENT, "sub": "s1", "token_use": "id",
        "email": "Alice@X.com", "email_verified": True, "iat": now, "exp": now + 600, **over,
    }
    return jwt.encode(claims, KEY, algorithm="RS256")


@pytest.fixture(autouse=True)
def cfg(monkeypatch, tmp_path):
    monkeypatch.setattr(
        cognito_auth.utils,
        "load_config",
        lambda: {
            "cognito_user_pool_id": POOL, "cognito_region": REGION,
            "cognito_domain": "d.auth.us-west-2.amazoncognito.com", "cognito_client_id": CLIENT,
        },
    )
    monkeypatch.setattr(cognito_auth.utils, "SESSION_STORAGE_DIR", str(tmp_path))
    monkeypatch.setitem(cognito_auth._jwks_clients, ISS, _FakeJwks())


def _login(monkeypatch, id_token):
    url = cognito_auth.build_login_url("https://app.example/api/session/cognito/callback")
    state = url.split("state=")[1].split("&")[0]
    monkeypatch.setattr(
        cognito_auth,
        "_token_request",
        lambda f: {"id_token": id_token, "access_token": "at", "refresh_token": "rt", "expires_in": 3600},
    )
    return state


def test_login_url_is_google_only_pkce():
    url = cognito_auth.build_login_url("https://app.example/cb")
    assert "identity_provider=Google" in url and "code_challenge_method=S256" in url


def test_login_stores_tokens_and_returns_id_token(monkeypatch):
    state = _login(monkeypatch, _id_token())
    claims = cognito_auth.finish_login(state, "code")
    assert claims["email"].lower() == "alice@x.com"
    assert cognito_auth.get_id_token("alice@x.com").count(".") == 2


def test_state_is_single_use(monkeypatch):
    state = _login(monkeypatch, _id_token())
    cognito_auth.finish_login(state, "code")
    with pytest.raises(ValueError):
        cognito_auth.finish_login(state, "code")


@pytest.mark.parametrize("over", [{"aud": "other"}, {"token_use": "access"}, {"email_verified": False}])
def test_bad_id_tokens_are_rejected(monkeypatch, over):
    state = _login(monkeypatch, _id_token(**over))
    with pytest.raises(ValueError):
        cognito_auth.finish_login(state, "code")


def test_expired_token_is_refreshed(monkeypatch):
    state = _login(monkeypatch, _id_token())
    cognito_auth.finish_login(state, "code")
    path = cognito_auth._token_path("alice@x.com")
    rec = cognito_auth._read_json(path)
    rec["expires_at"] = int(time.time()) - 10
    cognito_auth._write_json(path, rec)
    monkeypatch.setattr(cognito_auth, "_token_request", lambda f: {"id_token": "NEW.ID.TOKEN", "expires_in": 3600})
    assert cognito_auth.get_id_token("alice@x.com") == "NEW.ID.TOKEN"
    assert cognito_auth._read_json(path)["refresh_token"] == "rt"


def test_clear_removes_tokens(monkeypatch):
    state = _login(monkeypatch, _id_token())
    cognito_auth.finish_login(state, "code")
    cognito_auth.clear("alice@x.com")
    assert cognito_auth.get_id_token("alice@x.com") == ""
