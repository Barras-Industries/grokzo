"""Read-only enforcement at the HTTP layer.

Every request Grokzo sends to Monzo goes through `ReadOnlyTransport`. It allows the read endpoints Grokzo uses
plus the OAuth token exchange, and raises `ForbiddenMonzoCall` for anything else *before* the request leaves the
process. A bug, a prompt injection or a future contributor cannot reach pot withdrawals, transaction edits,
feed items or webhooks through this client.
"""

from __future__ import annotations

import re

import httpx

API_HOST = "api.monzo.com"

# (method, path regex). Paths are matched in full.
ALLOWED: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("GET", re.compile(r"/ping/whoami")),
    ("GET", re.compile(r"/accounts")),
    ("GET", re.compile(r"/balance")),
    ("GET", re.compile(r"/pots")),
    ("GET", re.compile(r"/transactions")),
    ("GET", re.compile(r"/transactions/tx_[A-Za-z0-9]+")),
    ("POST", re.compile(r"/oauth2/token")),
)


class ForbiddenMonzoCall(RuntimeError):
    """Raised when code tries to send a request outside the read-only allowlist."""


def is_allowed(method: str, url: httpx.URL) -> bool:
    if url.scheme != "https" or url.host != API_HOST:
        return False
    return any(method == m and pattern.fullmatch(url.path) for m, pattern in ALLOWED)


class ReadOnlyTransport(httpx.AsyncBaseTransport):
    def __init__(self, inner: httpx.AsyncBaseTransport | None = None) -> None:
        self._inner = inner or httpx.AsyncHTTPTransport(retries=1)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if not is_allowed(request.method, request.url):
            # Path only: never echo query strings or bodies, which may hold tokens.
            raise ForbiddenMonzoCall(f"blocked {request.method} {request.url.host}{request.url.path}")
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()
