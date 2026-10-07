"""Read-only Monzo adapter implementing `ReadOnlyBankProvider`.

Token lifecycle (confidential client):
- `authorize_url()` -> user logs in at auth.monzo.com -> `exchange_code()` stores access + refresh tokens.
- The user must then approve access in the Monzo app; until then calls return 403.
- Access tokens last ~6 hours. We refresh 5 minutes early, or once on a 401. Monzo refresh tokens are single
  use, so the new pair is written to the database *before* it is used.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx

from grokzo.bank import models
from grokzo.bank.provider import BankAuthError, BankError, BankRateLimited, BankUnavailable
from grokzo.monzo import mapper
from grokzo.monzo.guard import ReadOnlyTransport
from grokzo.storage.secrets import SecretStore

log = logging.getLogger("grokzo.monzo")

API = "https://api.monzo.com"
AUTH = "https://auth.monzo.com/"
TOKEN_SECRET = "monzo_tokens"  # noqa: S105 - a storage key name, not a secret
PAGE_LIMIT = 100
# Monzo returns 400 for windows longer than about a year; stay well inside it.
HISTORY_WINDOW = timedelta(days=300)
REFRESH_MARGIN_S = 300

NEEDS_REAPPROVAL = (
    "Monzo has not granted access. Open the Monzo app and approve Grokzo (or re-approve it: Monzo asks every "
    "90 days), then try again."
)
NOT_CONNECTED = "Grokzo is not connected to Monzo yet. The owner needs to visit /monzo/connect on the server."


class MonzoProvider:
    name = "monzo"

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        secrets_store: SecretStore,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.time,
        max_retries: int = 2,
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._redirect_uri = redirect_uri
        self._secrets = secrets_store
        self._clock = clock
        self._max_retries = max_retries
        self._refresh_lock = asyncio.Lock()
        self._http = httpx.AsyncClient(
            base_url=API,
            transport=ReadOnlyTransport(transport),
            timeout=httpx.Timeout(20.0, connect=10.0),
            headers={"User-Agent": "grokzo/0.1 (+https://grokzo.com)"},
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    # ---------------------------------------------------------------- OAuth
    def authorize_url(self, state: str) -> str:
        q = {
            "client_id": self._client_id,
            "redirect_uri": self._redirect_uri,
            "response_type": "code",
            "state": state,
        }
        return AUTH + "?" + urlencode(q)

    @staticmethod
    def new_state() -> str:
        return secrets.token_urlsafe(32)

    def is_connected(self) -> bool:
        return self._secrets.get_json(TOKEN_SECRET) is not None

    def disconnect(self) -> None:
        """Forget tokens locally. (We deliberately do not call /oauth2/logout: it is outside the allowlist.)"""
        self._secrets.delete(TOKEN_SECRET)

    async def exchange_code(self, code: str) -> str:
        data = await self._token_request(
            {
                "grant_type": "authorization_code",
                "client_id": self._client_id,
                "client_secret": self._client_secret,
                "redirect_uri": self._redirect_uri,
                "code": code,
            }
        )
        self._store_tokens(data)
        return data.get("user_id", "")

    async def _token_request(self, form: dict[str, str]) -> dict[str, Any]:
        try:
            r = await self._http.post("/oauth2/token", data=form)
        except httpx.HTTPError as e:
            raise BankUnavailable(f"Monzo token endpoint unreachable ({type(e).__name__})") from None
        if r.status_code >= 500:
            raise BankUnavailable(f"Monzo token endpoint returned {r.status_code}")
        if r.status_code != 200:
            code = _error_code(r)
            # Never include the body: it can echo the client id or code.
            raise BankAuthError(f"Monzo rejected the token request ({r.status_code} {code or 'error'})")
        return r.json()

    def _store_tokens(self, data: dict[str, Any]) -> None:
        if "access_token" not in data:
            raise BankAuthError("Monzo token response had no access token")
        self._secrets.put_json(
            TOKEN_SECRET,
            {
                "access_token": data["access_token"],
                "refresh_token": data.get("refresh_token"),
                "expires_at": self._clock() + int(data.get("expires_in", 21600)),
                "user_id": data.get("user_id"),
                "obtained_at": self._clock(),
            },
        )

    async def _access_token(self, force_refresh: bool = False) -> str:
        tok = self._secrets.get_json(TOKEN_SECRET)
        if tok is None:
            raise BankAuthError(NOT_CONNECTED)
        if not force_refresh and tok["expires_at"] - self._clock() > REFRESH_MARGIN_S:
            return tok["access_token"]
        async with self._refresh_lock:
            current = self._secrets.get_json(TOKEN_SECRET)
            if current is None:
                raise BankAuthError(NOT_CONNECTED)
            # Another task refreshed while we waited.
            if current["access_token"] != tok["access_token"] and current["expires_at"] > self._clock():
                return current["access_token"]
            if not current.get("refresh_token"):
                raise BankAuthError(
                    "Monzo access token expired and there is no refresh token. "
                    "Use a confidential Monzo OAuth client and reconnect at /monzo/connect."
                )
            log.info("refreshing Monzo access token")
            data = await self._token_request(
                {
                    "grant_type": "refresh_token",
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "refresh_token": current["refresh_token"],
                }
            )
            self._store_tokens(data)
            return data["access_token"]

    def token_info(self) -> dict[str, Any]:
        """Non-secret token facts for /health."""
        tok = self._secrets.get_json(TOKEN_SECRET)
        if tok is None:
            return {"connected": False}
        return {
            "connected": True,
            "access_token_expires_in_s": int(tok["expires_at"] - self._clock()),
            "has_refresh_token": bool(tok.get("refresh_token")),
            "authorised_at": datetime.fromtimestamp(tok.get("obtained_at", 0), UTC).isoformat(),
        }

    # ---------------------------------------------------------------- HTTP
    async def _get(self, path: str, params: list[tuple[str, str]] | None = None) -> dict[str, Any]:
        refreshed = False
        attempt = 0
        while True:
            token = await self._access_token()
            try:
                r = await self._http.get(path, params=params, headers={"Authorization": f"Bearer {token}"})
            except httpx.HTTPError as e:
                if attempt < self._max_retries:
                    attempt += 1
                    await asyncio.sleep(0.5 * 2**attempt)
                    continue
                raise BankUnavailable(f"Monzo API unreachable ({type(e).__name__})") from None
            if r.status_code == 200:
                return r.json()
            code = _error_code(r) or ""
            if r.status_code == 401 and not refreshed:
                refreshed = True
                await self._access_token(force_refresh=True)
                continue
            if r.status_code == 401:
                raise BankAuthError("Monzo rejected the access token. Reconnect at /monzo/connect.")
            if r.status_code == 403 or code.startswith("forbidden"):
                raise BankAuthError(NEEDS_REAPPROVAL)
            if r.status_code == 429 or r.status_code >= 500:
                if attempt < self._max_retries:
                    attempt += 1
                    retry_after = r.headers.get("retry-after")
                    delay = float(retry_after) if retry_after and retry_after.isdigit() else 0.5 * 2**attempt
                    await asyncio.sleep(min(delay, 10.0))
                    continue
                if r.status_code == 429:
                    raise BankRateLimited("Monzo is rate limiting requests; try again in a minute.")
                raise BankUnavailable(f"Monzo API returned {r.status_code}")
            if r.status_code == 404:
                raise BankError("Not found at Monzo.")
            raise BankError(f"Monzo API returned {r.status_code} {code}".strip())

    async def whoami(self) -> dict[str, Any]:
        return await self._get("/ping/whoami")

    # ---------------------------------------------------------------- ReadOnlyBankProvider
    async def accounts(self) -> list[models.Account]:
        data = await self._get("/accounts")
        return [mapper.account(a) for a in data.get("accounts", [])]

    async def balance(self, account_id: str) -> models.Balance:
        data = await self._get("/balance", [("account_id", account_id)])
        return mapper.balance(account_id, data, datetime.now(UTC))

    async def pots(self, account_id: str) -> list[models.Pot]:
        data = await self._get("/pots", [("current_account_id", account_id)])
        return [mapper.pot(account_id, p) for p in data.get("pots", [])]

    async def transaction(self, transaction_id: str) -> models.Transaction:
        data = await self._get(f"/transactions/{transaction_id}", [("expand[]", "merchant")])
        return mapper.transaction(data["transaction"])

    async def transactions_raw(
        self, account_id: str, since: datetime | str | None = None, before: datetime | None = None
    ) -> AsyncIterator[tuple[models.Transaction, dict[str, Any]]]:
        """Yield (normalised, raw) oldest first. `since` may be a datetime or a transaction id."""
        end = before or datetime.now(UTC) + timedelta(minutes=1)
        if isinstance(since, str):
            cursor: str | None = since
            window_start = None
        else:
            cursor = None
            window_start = since or end - timedelta(days=89)
        while True:
            window_end = end if window_start is None else min(end, window_start + HISTORY_WINDOW)
            params = [
                ("account_id", account_id),
                ("limit", str(PAGE_LIMIT)),
                ("expand[]", "merchant"),
                ("before", _rfc3339(window_end)),
                ("since", cursor if cursor else _rfc3339(window_start)),  # type: ignore[arg-type]
            ]
            data = await self._get("/transactions", params)
            items = data.get("transactions", [])
            for raw in items:
                raw.setdefault("account_id", account_id)
                yield mapper.transaction(raw), raw
            if len(items) >= PAGE_LIMIT:
                cursor = items[-1]["id"]
                continue
            if window_start is None or window_end >= end:
                return
            window_start, cursor = window_end, None

    async def transactions(
        self, account_id: str, since: datetime | str | None = None, before: datetime | None = None
    ) -> AsyncIterator[models.Transaction]:
        async for t, _ in self.transactions_raw(account_id, since, before):
            yield t


def _rfc3339(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _error_code(r: httpx.Response) -> str | None:
    try:
        body = r.json()
    except ValueError:
        return None
    if isinstance(body, dict):
        code = body.get("code") or body.get("error")
        return str(code)[:80] if code else None
    return None
