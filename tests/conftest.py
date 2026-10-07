from __future__ import annotations

import base64
import hashlib
import secrets
from datetime import date
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from starlette.testclient import TestClient

from grokzo import config
from grokzo.demo import DemoProvider
from grokzo.server.app import create_app

OWNER_PW = "correct horse battery staple"
STATIC = "static-token-" + "s" * 40
GROK_REDIRECT = "https://grok.com/connectors/oauth/callback"
TODAY = date(2026, 10, 6)


def env(tmp_path, **over: str) -> dict[str, str]:
    e = {
        "GROKZO_PUBLIC_URL": "http://localhost:8000",
        "GROKZO_SECRET_KEY": "k" * 48,
        "GROKZO_OWNER_PASSWORD": OWNER_PW,
        "GROKZO_DB_PATH": str(tmp_path / "grokzo.sqlite3"),
        "GROKZO_STATIC_TOKENS": STATIC,
        "GROKZO_DEMO": "1",
    }
    e.update(over)
    return e


@pytest.fixture
def settings(tmp_path):
    return config.load(env(tmp_path))


@pytest.fixture
def demo_provider():
    # Anchored to the real clock so relative periods ("yesterday") line up with the tools.
    return DemoProvider()


@pytest.fixture
def client(settings, demo_provider):
    app, state = create_app(settings, provider=demo_provider)
    with TestClient(app, base_url="http://localhost:8000") as c:
        c.app_state = state  # type: ignore[attr-defined]
        yield c


def pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def register(c: TestClient, redirect: str = GROK_REDIRECT) -> Any:
    return c.post(
        "/register",
        json={
            "client_name": "Grok",
            "redirect_uris": [redirect],
            "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
        },
    )


def owner_login(c: TestClient, password: str = OWNER_PW, next_path: str = "/monzo/connect") -> Any:
    return c.post("/owner/login", data={"password": password, "next": next_path}, follow_redirects=False)


def full_oauth(c: TestClient) -> dict[str, Any]:
    """Do what Grok does: register, authorize (owner approves), exchange code. Returns the token response."""
    client_id = register(c).json()["client_id"]
    verifier, challenge = pkce()
    r = c.get(
        "/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": GROK_REDIRECT,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "grok-state",
            "resource": "http://localhost:8000/mcp",
        },
        follow_redirects=False,
    )
    assert r.status_code in (302, 307), r.text
    consent_url = r.headers["location"]
    assert owner_login(c, next_path=urlparse(consent_url).path + "?" + urlparse(consent_url).query).status_code == 303
    page = c.get(consent_url)
    assert page.status_code == 200 and "Approve read access" in page.text
    rid = parse_qs(urlparse(consent_url).query)["request"][0]
    csrf = page.text.split('name="csrf" value="')[1].split('"')[0]
    r = c.post("/oauth/consent", data={"request": rid, "csrf": csrf, "decision": "approve"}, follow_redirects=False)
    assert r.status_code == 303
    back = urlparse(r.headers["location"])
    assert f"{back.scheme}://{back.netloc}{back.path}" == GROK_REDIRECT
    q = parse_qs(back.query)
    assert q["state"] == ["grok-state"]
    tok = c.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "code": q["code"][0],
            "redirect_uri": GROK_REDIRECT,
            "client_id": client_id,
            "code_verifier": verifier,
        },
    )
    assert tok.status_code == 200, tok.text
    out = tok.json()
    out["client_id"] = client_id
    return out


MCP_HEADERS = {"accept": "application/json, text/event-stream", "content-type": "application/json"}


def mcp(c: TestClient, token: str | None, method: str, params: dict | None = None, rid: int = 1) -> Any:
    h = dict(MCP_HEADERS)
    if token:
        h["authorization"] = f"Bearer {token}"
    body: dict[str, Any] = {"jsonrpc": "2.0", "id": rid, "method": method}
    if params is not None:
        body["params"] = params
    return c.post("/mcp", json=body, headers=h)


def initialize(c: TestClient, token: str) -> Any:
    return mcp(
        c,
        token,
        "initialize",
        {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "grok-test", "version": "1"}},
    )


def call_tool(c: TestClient, token: str, name: str, args: dict | None = None) -> Any:
    r = mcp(c, token, "tools/call", {"name": name, "arguments": args or {}}, rid=7)
    assert r.status_code == 200, r.text
    return r.json()
