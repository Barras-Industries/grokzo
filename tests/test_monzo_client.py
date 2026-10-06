"""Monzo adapter against a mocked Monzo API (respx). No real credentials anywhere."""

from __future__ import annotations

import httpx
import pytest
import respx

from grokzo.bank.provider import BankAuthError, BankRateLimited, BankUnavailable
from grokzo.monzo.client import TOKEN_SECRET, MonzoProvider
from grokzo.monzo.guard import ForbiddenMonzoCall, ReadOnlyTransport, is_allowed
from grokzo.storage.db import Database
from grokzo.storage.secrets import SecretStore

API = "https://api.monzo.com"


class Clock:
    def __init__(self, t: float = 1_800_000_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def store(tmp_path):
    return SecretStore(Database(tmp_path / "m.sqlite3"), "k" * 40)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def monzo(store, clock):
    p = MonzoProvider("oauth2client_1", "secret", "https://x.example/monzo/callback", store, clock=clock, max_retries=1)
    store.put_json(
        TOKEN_SECRET,
        {"access_token": "AT1", "refresh_token": "RT1", "expires_at": clock() + 21600, "user_id": "user_1"},
    )
    return p


def tx(i: int, amount: int = -500, **kw) -> dict:
    return {
        "id": f"tx_{i:05d}",
        "account_id": "acc_1",
        "amount": amount,
        "currency": "GBP",
        "created": f"2026-09-{1 + i % 28:02d}T12:00:00.123Z",
        "settled": "",
        "description": "PRET",
        "category": "eating_out",
        "merchant": {"id": "merch_1", "name": "Pret A Manger", "category": "eating_out"},
        "metadata": {},
        "notes": "",
        "is_load": False,
        **kw,
    }


# ------------------------------------------------------------------ read-only guard


@pytest.mark.parametrize(
    ("method", "url"),
    [
        ("PUT", f"{API}/pots/pot_1/deposit"),
        ("PUT", f"{API}/pots/pot_1/withdraw"),
        ("PATCH", f"{API}/transactions/tx_1"),
        ("POST", f"{API}/feed"),
        ("POST", f"{API}/attachment/upload"),
        ("POST", f"{API}/attachment/register"),
        ("POST", f"{API}/attachment/deregister"),
        ("PUT", f"{API}/transaction-receipts"),
        ("DELETE", f"{API}/transaction-receipts"),
        ("POST", f"{API}/webhooks"),
        ("DELETE", f"{API}/webhooks/wh_1"),
        ("POST", f"{API}/oauth2/logout"),
        ("GET", f"{API}/webhooks"),
        ("GET", "https://evil.example/accounts"),
        ("GET", "http://api.monzo.com/accounts"),
        ("GET", f"{API}/transactions/tx_1/attachments"),
    ],
)
async def test_guard_blocks_everything_outside_the_allowlist(method, url):
    assert not is_allowed(method, httpx.URL(url))
    async with httpx.AsyncClient(transport=ReadOnlyTransport(httpx.MockTransport(lambda r: httpx.Response(200)))) as c:
        with pytest.raises(ForbiddenMonzoCall) as e:
            await c.request(method, url)
    assert "?" not in str(e.value)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/accounts"),
        ("GET", "/balance"),
        ("GET", "/pots"),
        ("GET", "/transactions"),
        ("GET", "/transactions/tx_00009Abc"),
        ("GET", "/ping/whoami"),
        ("POST", "/oauth2/token"),
    ],
)
def test_guard_allows_reads(method, path):
    assert is_allowed(method, httpx.URL(API + path))


def test_provider_has_no_write_methods():
    banned = (
        "deposit",
        "withdraw",
        "transfer",
        "pay",
        "patch",
        "put",
        "delete",
        "feed",
        "webhook",
        "attach",
        "receipt",
    )
    names = [n for n in dir(MonzoProvider) if not n.startswith("__")]
    assert not [n for n in names if any(b in n.lower() for b in banned)]


# ------------------------------------------------------------------ OAuth


def test_authorize_url(monzo):
    url = httpx.URL(monzo.authorize_url("st"))
    assert url.host == "auth.monzo.com"
    assert url.params["response_type"] == "code" and url.params["state"] == "st"


@respx.mock
async def test_exchange_code_stores_tokens(store, clock):
    p = MonzoProvider("cid", "csec", "https://x.example/monzo/callback", store, clock=clock)
    route = respx.post(f"{API}/oauth2/token").respond(
        200, json={"access_token": "A", "refresh_token": "R", "expires_in": 21600, "user_id": "u"}
    )
    assert await p.exchange_code("code123") == "u"
    sent = route.calls.last.request.content.decode()
    assert "grant_type=authorization_code" in sent and "code=code123" in sent
    assert store.get_json(TOKEN_SECRET)["refresh_token"] == "R"


@respx.mock
async def test_exchange_code_failure_does_not_leak_body(store, clock):
    p = MonzoProvider("cid", "csec", "https://x.example/cb", store, clock=clock)
    respx.post(f"{API}/oauth2/token").respond(400, json={"code": "bad_request.client_not_enabled", "secret": "LEAK"})
    with pytest.raises(BankAuthError) as e:
        await p.exchange_code("c")
    assert "LEAK" not in str(e.value) and "client_not_enabled" in str(e.value)


@respx.mock
async def test_expired_access_token_is_refreshed_and_rotated(monzo, store, clock):
    clock.t += 21600  # past expiry
    refresh = respx.post(f"{API}/oauth2/token").respond(
        200, json={"access_token": "AT2", "refresh_token": "RT2", "expires_in": 21600}
    )
    accounts = respx.get(f"{API}/accounts").respond(200, json={"accounts": []})
    await monzo.accounts()
    assert "refresh_token=RT1" in refresh.calls.last.request.content.decode()
    assert accounts.calls.last.request.headers["authorization"] == "Bearer AT2"
    saved = store.get_json(TOKEN_SECRET)
    assert saved["refresh_token"] == "RT2" and saved["access_token"] == "AT2"


@respx.mock
async def test_401_triggers_one_refresh_then_retry(monzo):
    respx.post(f"{API}/oauth2/token").respond(200, json={"access_token": "AT2", "refresh_token": "RT2"})
    route = respx.get(f"{API}/accounts")
    route.side_effect = [
        httpx.Response(401, json={"code": "unauthorized.bad_access_token"}),
        httpx.Response(200, json={"accounts": []}),
    ]
    assert await monzo.accounts() == []
    assert route.call_count == 2


@respx.mock
async def test_invalid_refresh_token_is_auth_error(monzo, clock):
    clock.t += 30000
    respx.post(f"{API}/oauth2/token").respond(401, json={"code": "unauthorized.bad_refresh_token"})
    with pytest.raises(BankAuthError):
        await monzo.accounts()


@respx.mock
async def test_forbidden_means_reapproval(monzo):
    respx.get(f"{API}/accounts").respond(403, json={"code": "forbidden.insufficient_permissions"})
    with pytest.raises(BankAuthError) as e:
        await monzo.accounts()
    assert "approve" in str(e.value).lower()


async def test_not_connected(store, clock):
    p = MonzoProvider("cid", "csec", "https://x/cb", store, clock=clock)
    with pytest.raises(BankAuthError) as e:
        await p.accounts()
    assert "/monzo/connect" in str(e.value)


# ------------------------------------------------------------------ availability


@respx.mock
async def test_server_errors_are_retried_then_unavailable(monzo, monkeypatch):
    monkeypatch.setattr("grokzo.monzo.client.asyncio.sleep", _no_sleep)
    route = respx.get(f"{API}/accounts").respond(503)
    with pytest.raises(BankUnavailable):
        await monzo.accounts()
    assert route.call_count == 2


@respx.mock
async def test_network_error_is_unavailable(monzo, monkeypatch):
    monkeypatch.setattr("grokzo.monzo.client.asyncio.sleep", _no_sleep)
    respx.get(f"{API}/accounts").mock(side_effect=httpx.ConnectError("boom"))
    with pytest.raises(BankUnavailable):
        await monzo.accounts()


@respx.mock
async def test_rate_limited(monzo, monkeypatch):
    monkeypatch.setattr("grokzo.monzo.client.asyncio.sleep", _no_sleep)
    respx.get(f"{API}/accounts").respond(429)
    with pytest.raises(BankRateLimited):
        await monzo.accounts()


async def _no_sleep(_s: float) -> None:
    return None


# ------------------------------------------------------------------ data


@respx.mock
async def test_balance_and_pots(monzo):
    respx.get(f"{API}/balance").respond(
        200, json={"balance": 12345, "total_balance": 99999, "currency": "GBP", "spend_today": -250}
    )
    respx.get(f"{API}/pots").respond(
        200,
        json={
            "pots": [
                {
                    "id": "pot_1",
                    "name": "Savings",
                    "balance": 500,
                    "currency": "GBP",
                    "created": "2026-01-01T00:00:00Z",
                },
                {"id": "pot_2", "name": "Gone", "balance": 0, "currency": "GBP", "deleted": True},
            ]
        },
    )
    b = await monzo.balance("acc_1")
    assert b.balance.minor == 12345 and b.total_balance.minor == 99999 and b.spend_today.minor == -250
    pots = await monzo.pots("acc_1")
    assert [p.deleted for p in pots] == [False, True]
    assert respx.calls[-1].request.url.params["current_account_id"] == "acc_1"


@respx.mock
async def test_transactions_page_with_since_tx_id(monzo):
    page1 = [tx(i) for i in range(100)]
    page2 = [tx(i) for i in range(100, 130)]
    route = respx.get(f"{API}/transactions")
    route.side_effect = [
        httpx.Response(200, json={"transactions": page1}),
        httpx.Response(200, json={"transactions": page2}),
    ]
    out = [t async for t in monzo.transactions("acc_1", since="tx_start")]
    assert len(out) == 130
    second = route.calls[1].request.url.params
    assert second["since"] == "tx_00099"
    assert second.get_list("expand[]") == ["merchant"]
    assert second["limit"] == "100"


@respx.mock
async def test_full_history_is_walked_in_windows_under_a_year(monzo):
    from datetime import UTC, datetime

    route = respx.get(f"{API}/transactions").respond(200, json={"transactions": []})
    since = datetime(2023, 1, 1, tzinfo=UTC)
    _ = [t async for t in monzo.transactions("acc_1", since=since, before=datetime(2026, 10, 1, tzinfo=UTC))]
    assert route.call_count >= 4
    for call in route.calls:
        p = call.request.url.params
        a = datetime.fromisoformat(p["since"].replace("Z", "+00:00"))
        b = datetime.fromisoformat(p["before"].replace("Z", "+00:00"))
        assert (b - a).days <= 300


@respx.mock
async def test_single_transaction_expands_merchant(monzo):
    route = respx.get(f"{API}/transactions/tx_00001").respond(200, json={"transaction": tx(1)})
    t = await monzo.transaction("tx_00001")
    assert t.merchant.name == "Pret A Manger"
    assert route.calls.last.request.url.params["expand[]"] == "merchant"
