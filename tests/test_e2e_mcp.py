"""End to end: what Grok does, in process. Discovery, registration, owner consent, PKCE, MCP calls."""

from __future__ import annotations

from conftest import GROK_REDIRECT, STATIC, call_tool, full_oauth, initialize, mcp, owner_login, pkce, register

TOOLS = {
    "get_accounts",
    "get_balance",
    "get_pots",
    "get_transactions",
    "get_transaction",
    "search_transactions",
    "spending_by_merchant",
    "spending_by_category",
    "monthly_cashflow",
    "largest_transactions",
    "recurring_payments",
}


def test_unauthenticated_mcp_points_to_resource_metadata(client):
    r = mcp(client, None, "tools/list")
    assert r.status_code == 401
    assert "resource_metadata=" in r.headers["www-authenticate"]
    prm = client.get("/.well-known/oauth-protected-resource/mcp").json()
    assert prm["resource"] == "http://localhost:8000/mcp"
    asm = client.get("/.well-known/oauth-authorization-server").json()
    assert asm["registration_endpoint"].endswith("/register")
    assert "S256" in asm["code_challenge_methods_supported"]


def test_registration_rejects_unknown_redirect(client):
    r = register(client, "https://evil.example/callback")
    assert r.status_code == 400
    assert r.json()["error"] == "invalid_redirect_uri"


def test_consent_requires_owner_and_right_password(client):
    client_id = register(client).json()["client_id"]
    _, challenge = pkce()
    r = client.get(
        "/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": GROK_REDIRECT,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "s",
        },
        follow_redirects=False,
    )
    consent = r.headers["location"]
    # Not signed in: bounced to login, no code issued.
    r = client.get(consent, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/owner/login")
    assert owner_login(client, password="wrong password!!").status_code == 401
    # Open redirect protection on next=
    r = owner_login(client, next_path="//evil.example/")
    assert r.status_code == 303 and r.headers["location"] == "/monzo/connect"


def test_consent_post_without_csrf_is_refused(client):
    owner_login(client)
    r = client.post("/oauth/consent", data={"request": "x", "decision": "approve"})
    assert r.status_code == 403


def test_full_grok_flow_and_tools(client):
    tok = full_oauth(client)
    access = tok["access_token"]
    init = initialize(client, access)
    assert init.status_code == 200, init.text
    assert init.json()["result"]["serverInfo"]["name"] == "grokzo"
    assert "read-only" in init.json()["result"]["instructions"]

    tools = mcp(client, access, "tools/list").json()["result"]["tools"]
    assert {t["name"] for t in tools} == TOOLS
    for t in tools:
        assert t["annotations"]["readOnlyHint"] is True
        assert t["annotations"]["destructiveHint"] is False
        assert len(t["description"]) > 80, t["name"]

    res = call_tool(client, access, "get_balance")["result"]
    assert not res.get("isError")
    bal = res["structuredContent"]["accounts"][0]["balance"]
    assert bal == {"minor_units": 184233, "value": "1842.33", "currency": "GBP", "display": "£1,842.33"}

    res = call_tool(client, access, "get_transactions", {"period": "yesterday"})["result"]
    sc = res["structuredContent"]
    names = {t["name"] for t in sc["transactions"]}
    assert {"Pret A Manger", "Tesco", "Trainline"} <= names
    assert sc["period"]["label"] == "yesterday"

    res = call_tool(client, access, "search_transactions", {"query": "jlc"})["result"]
    first = res["structuredContent"]["transactions"][0]
    assert first["name"] == "JLCPCB" and first["direction"] == "debit"
    detail = call_tool(client, access, "get_transaction", {"transaction_id": first["id"]})["result"]
    assert detail["structuredContent"]["transaction"]["local_amount"]["currency"] == "USD"

    res = call_tool(client, access, "recurring_payments")["result"]["structuredContent"]
    rec = {r["name"]: r for r in res["recurring"]}
    assert rec["Netflix"]["cadence"] == "monthly" and rec["Netflix"]["typical_amount"]["minor_units"] == 1899
    assert "Pret A Manger" not in rec  # irregular coffee is not a subscription

    res = call_tool(client, access, "monthly_cashflow", {"months": 2})["result"]["structuredContent"]
    assert len(res["months"]) == 2

    for name in ("get_accounts", "get_pots", "spending_by_merchant", "spending_by_category", "largest_transactions"):
        assert not call_tool(client, access, name)["result"].get("isError"), name


def test_refresh_rotation(client):
    tok = full_oauth(client)
    form = {"grant_type": "refresh_token", "refresh_token": tok["refresh_token"], "client_id": tok["client_id"]}
    r1 = client.post("/token", data=form)
    assert r1.status_code == 200
    assert r1.json()["refresh_token"] != tok["refresh_token"]
    # The old refresh token is single use.
    assert client.post("/token", data=form).status_code == 400
    assert initialize(client, r1.json()["access_token"]).status_code == 200


def test_code_cannot_be_replayed_or_used_without_verifier(client):
    client_id = register(client).json()["client_id"]
    verifier, challenge = pkce()
    r = client.get(
        "/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": GROK_REDIRECT,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        },
        follow_redirects=False,
    )
    consent = r.headers["location"]
    owner_login(client)
    page = client.get(consent)
    rid = consent.split("request=")[1]
    csrf = page.text.split('name="csrf" value="')[1].split('"')[0]
    r = client.post(
        "/oauth/consent", data={"request": rid, "csrf": csrf, "decision": "approve"}, follow_redirects=False
    )
    code = r.headers["location"].split("code=")[1].split("&")[0]
    base = {"grant_type": "authorization_code", "code": code, "redirect_uri": GROK_REDIRECT, "client_id": client_id}
    assert client.post("/token", data={**base, "code_verifier": "wrong" * 10}).status_code == 400
    assert client.post("/token", data={**base, "code_verifier": verifier}).status_code == 200
    assert client.post("/token", data={**base, "code_verifier": verifier}).status_code == 400


def test_static_token_and_bad_tokens(client):
    assert initialize(client, STATIC).status_code == 200
    assert initialize(client, "nope").status_code == 401
    assert initialize(client, STATIC + "x").status_code == 401


def test_malformed_mcp_calls(client):
    h = {"authorization": f"Bearer {STATIC}", "accept": "application/json, text/event-stream"}
    r = client.post("/mcp", content=b"{not json", headers={**h, "content-type": "application/json"})
    assert r.status_code == 400
    res = call_tool(client, STATIC, "no_such_tool")
    assert res.get("error") or res["result"]["isError"]
    res = call_tool(client, STATIC, "get_transactions", {"limit": 100000})["result"]
    assert res["isError"]
    res = call_tool(client, STATIC, "get_transactions", {"from_date": "yesterday-ish"})["result"]
    assert res["isError"] and "from_date" in res["content"][0]["text"]
    res = call_tool(client, STATIC, "get_transaction", {"transaction_id": "../../etc/passwd"})["result"]
    assert res["isError"]
    res = call_tool(client, STATIC, "search_transactions", {})["result"]
    assert res["isError"]


def test_health_endpoints(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/health").status_code == 401
    r = client.get("/health", headers={"authorization": f"Bearer {STATIC}"})
    assert r.status_code == 200
    body = r.json()
    assert body["monzo"]["mode"] == "demo"
    assert "requests" in body


def test_security_headers_and_host_check(client):
    r = client.get("/")
    assert r.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    r = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        headers={"authorization": f"Bearer {STATIC}", "host": "evil.example", "accept": "application/json"},
    )
    assert r.status_code in (400, 403, 421)


def test_prm_at_root_and_manual_client_redirect(client):
    root = client.get("/.well-known/oauth-protected-resource").json()
    assert root["resource"] == "http://localhost:8000/mcp"
    assert root["authorization_servers"] == ["http://localhost:8000"]
    # The pre-registered public client used by Grok's manual "Client ID" form, with its trailing-slash callback.
    _, challenge = pkce()
    r = client.get(
        "/authorize",
        params={
            "response_type": "code",
            "client_id": "grok",
            "redirect_uri": "https://grok.com/connectors-oauth-exchange-code/",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        },
        follow_redirects=False,
    )
    assert r.status_code in (302, 307) and "/oauth/consent?request=" in r.headers["location"]
    r = client.get(
        "/authorize",
        params={
            "response_type": "code",
            "client_id": "grok",
            "redirect_uri": "https://grok.com.evil.example/cb",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        },
        follow_redirects=False,
    )
    assert r.status_code == 400


def test_raw_authorization_header_is_accepted(client):
    h = {"authorization": STATIC, "accept": "application/json, text/event-stream", "content-type": "application/json"}
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "xai", "version": "1"}},
    }
    assert client.post("/mcp", json=body, headers=h).status_code == 200
    assert client.post("/mcp", json=body, headers={**h, "authorization": "wrong-token"}).status_code == 401


def test_owner_logout_clears_session(client):
    owner_login(client)
    assert client.get("/monzo/connect", follow_redirects=False).status_code == 200
    client.post("/owner/logout")
    assert client.get("/monzo/connect", follow_redirects=False).status_code == 303


def test_accounts_do_not_expose_account_numbers(client):
    res = call_tool(client, STATIC, "get_accounts")["result"]["structuredContent"]
    assert all("account_number_last4" not in a and "sort_code" not in a for a in res["accounts"])
    tx = call_tool(client, STATIC, "search_transactions", {"query": "rent"})["result"]["structuredContent"]
    detail = call_tool(client, STATIC, "get_transaction", {"transaction_id": tx["transactions"][0]["id"]})
    assert "metadata" not in detail["result"]["structuredContent"]["transaction"]


def test_client_ip_uses_only_the_configured_header():
    from grokzo.server.app import client_ip

    scope = {
        "client": ("10.0.0.5", 1234),
        "headers": [(b"x-forwarded-for", b"6.6.6.6, 203.0.113.9"), (b"cf-connecting-ip", b"7.7.7.7")],
    }
    assert client_ip(scope, None) == "10.0.0.5"
    assert client_ip(scope, "x-forwarded-for") == "203.0.113.9"  # right-most: appended by our proxy
    assert client_ip(scope, "cf-connecting-ip") == "7.7.7.7"


def test_landing_without_public_repo_says_so(client):
    html = client.get("/").text
    assert "Your Monzo account. Over MCP." in html
    assert "{{" not in html
    assert "not public yet" in html and "github.com" not in html
    assert "Which payments look like recurring subscriptions?" in html
    assert "not a confirmed list of subscriptions" in html
    assert "does not mean your financial data stays on your server" in html
    assert "hashed at rest" not in html and "by construction" not in html.lower()
    assert "Not affiliated with or endorsed by Monzo or xAI." in html


def test_landing_with_repo_links_it(tmp_path, demo_provider):
    from conftest import env
    from starlette.testclient import TestClient

    from grokzo import config
    from grokzo.server.app import create_app

    s = config.load(env(tmp_path, GROKZO_REPO_URL="https://github.com/example/grokzo"))
    app, _ = create_app(s, provider=demo_provider)
    with TestClient(app, base_url="http://localhost:8000") as c:
        html = c.get("/").text
    assert 'href="https://github.com/example/grokzo"' in html
    assert "https://github.com/example/grokzo/blob/main/docs/SECURITY.md" in html
    assert "git clone https://github.com/example/grokzo.git" in html


def test_bad_repo_url_rejected(tmp_path):
    import pytest
    from conftest import env

    from grokzo import config

    with pytest.raises(config.ConfigError):
        config.load(env(tmp_path, GROKZO_REPO_URL='https://x.example/"><script>'))


def test_consent_shows_client_return_address_and_signer(client):
    client_id = register(client).json()["client_id"]
    _, challenge = pkce()
    r = client.get(
        "/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": GROK_REDIRECT,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        },
        follow_redirects=False,
    )
    owner_login(client)
    html = client.get(r.headers["location"]).text
    assert "Return address" in html and GROK_REDIRECT in html
    assert "Grok" in html and "the owner (passphrase sign-in)" in html
    assert "Allow read access" in html and "will be sent to\nGrok for processing" in html
