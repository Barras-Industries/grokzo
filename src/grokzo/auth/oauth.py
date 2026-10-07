"""Single-owner OAuth 2.1 authorisation server for the MCP endpoint.

Grok's custom connectors speak OAuth (authorization code + PKCE, dynamic client registration). Grokzo is its own
authorisation server, with one rule that makes it single-user: **an authorisation code is only issued after the
owner has signed in (see grokzo.auth.owner) and pressed Approve on Grokzo's consent page.** Anyone may register a
client; nobody but the owner can approve one.

Hardening:
- registration and authorisation only accept redirect URIs from an allowlist (Grok, Grok Bot, plus any extra
  ones the owner configures), so a code can never be delivered to an attacker's site;
- codes, access and refresh tokens are 256-bit random values; only their SHA-256 hashes are stored;
- codes live 5 minutes and are single use; refresh tokens rotate on every use;
- static bearer tokens (GROKZO_STATIC_TOKENS) are an alternative credential for clients that can send a header
  (Grok Bot, the xAI API), compared in constant time.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from grokzo.storage.db import Database

SCOPE = "monzo:read"
CODE_TTL_S = 300
PENDING_TTL_S = 600
STATIC_CLIENT_ID = "static-token"
# A fixed public client for connector forms that ask for a Client ID instead of using registration.
PUBLIC_CLIENT_ID = "grok"


def _h(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@dataclass
class PendingAuthorization:
    request_id: str
    client_id: str
    client_name: str | None
    redirect_uri: str
    redirect_uri_provided_explicitly: bool
    code_challenge: str
    state: str | None
    scopes: list[str]
    resource: str | None
    expires_at: float


class OwnerOAuthProvider:
    def __init__(
        self,
        db: Database,
        public_url: str,
        allowed_redirect_uris: tuple[str, ...],
        static_tokens: tuple[str, ...] = (),
        access_ttl_s: int = 3600,
        refresh_ttl_s: int = 30 * 86400,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.db = db
        self.public_url = public_url.rstrip("/")
        self.allowed_redirect_uris = allowed_redirect_uris
        self._static_hashes = [hashlib.sha256(t.encode()).digest() for t in static_tokens]
        self.access_ttl_s = access_ttl_s
        self.refresh_ttl_s = refresh_ttl_s
        self.clock = clock
        self._pending: dict[str, PendingAuthorization] = {}

    def _redirect_allowed(self, uri: str) -> bool:
        return uri in self.allowed_redirect_uris

    # ------------------------------------------------------------------ clients
    def _builtin_client(self) -> OAuthClientInformationFull:
        return OAuthClientInformationFull(
            client_id=PUBLIC_CLIENT_ID,
            client_name="Grok (pre-registered)",
            redirect_uris=list(self.allowed_redirect_uris),  # type: ignore[arg-type]
            token_endpoint_auth_method="none",  # noqa: S106 - public client, PKCE only
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
            scope=SCOPE,
        )

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        if client_id == PUBLIC_CLIENT_ID:
            return self._builtin_client()
        rows = self.db.query("SELECT info FROM oauth_clients WHERE client_id = ?", (client_id,))
        return OAuthClientInformationFull.model_validate_json(rows[0]["info"]) if rows else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        uris = [str(u) for u in client_info.redirect_uris or []]
        bad = [u for u in uris if not self._redirect_allowed(u)]
        if not uris or bad:
            raise RegistrationError(
                "invalid_redirect_uri",
                "redirect_uri not allowed by this server; set GROKZO_EXTRA_REDIRECT_URIS to add one",
            )
        count = self.db.query("SELECT COUNT(*) AS n FROM oauth_clients")[0]["n"]
        if count >= 50:
            # Prune the oldest registrations rather than grow without bound.
            self.db.execute(
                "DELETE FROM oauth_clients WHERE client_id IN "
                "(SELECT client_id FROM oauth_clients ORDER BY created ASC LIMIT 10)"
            )
        self.db.execute(
            "INSERT OR REPLACE INTO oauth_clients (client_id, info, created) VALUES (?, ?, datetime('now'))",
            (client_info.client_id, client_info.model_dump_json()),
        )

    # ------------------------------------------------------------------ authorize -> consent page
    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        redirect = str(params.redirect_uri)
        if not self._redirect_allowed(redirect):
            raise AuthorizeError("invalid_request", "redirect_uri not allowed")
        if params.resource and params.resource.rstrip("/") not in (self.public_url + "/mcp", self.public_url):
            raise AuthorizeError("invalid_target", "unknown resource")
        self._gc()
        rid = secrets.token_urlsafe(32)
        self._pending[rid] = PendingAuthorization(
            request_id=rid,
            client_id=client.client_id,
            client_name=client.client_name,
            redirect_uri=redirect,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            code_challenge=params.code_challenge,
            state=params.state,
            scopes=[SCOPE],
            resource=params.resource,
            expires_at=self.clock() + PENDING_TTL_S,
        )
        return f"{self.public_url}/oauth/consent?request={rid}"

    def pending(self, request_id: str) -> PendingAuthorization | None:
        self._gc()
        return self._pending.get(request_id)

    def deny(self, request_id: str) -> str | None:
        p = self._pending.pop(request_id, None)
        if p is None:
            return None
        return construct_redirect_uri(p.redirect_uri, error="access_denied", state=p.state)

    def approve(self, request_id: str) -> str | None:
        """Owner approved: mint a single-use code and return the client redirect URL."""
        p = self._pending.pop(request_id, None)
        if p is None or p.expires_at < self.clock():
            return None
        code = secrets.token_urlsafe(32)
        data = {
            "client_id": p.client_id,
            "redirect_uri": p.redirect_uri,
            "redirect_uri_provided_explicitly": p.redirect_uri_provided_explicitly,
            "code_challenge": p.code_challenge,
            "scopes": p.scopes,
            "resource": p.resource,
        }
        self.db.execute(
            "INSERT INTO oauth_codes (code_hash, data, expires_at) VALUES (?, ?, ?)",
            (_h(code), json.dumps(data), self.clock() + CODE_TTL_S),
        )
        return construct_redirect_uri(p.redirect_uri, code=code, state=p.state, iss=self.public_url)

    def _gc(self) -> None:
        now = self.clock()
        for k in [k for k, v in self._pending.items() if v.expires_at < now]:
            del self._pending[k]
        self.db.execute("DELETE FROM oauth_codes WHERE expires_at < ?", (now,))
        self.db.execute("DELETE FROM oauth_tokens WHERE expires_at IS NOT NULL AND expires_at < ?", (now,))

    # ------------------------------------------------------------------ code exchange
    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        rows = self.db.query("SELECT data, expires_at FROM oauth_codes WHERE code_hash = ?", (_h(authorization_code),))
        if not rows:
            return None
        d = json.loads(rows[0]["data"])
        if d["client_id"] != client.client_id:
            return None
        return AuthorizationCode(
            code=authorization_code,
            scopes=d["scopes"],
            expires_at=rows[0]["expires_at"],
            client_id=d["client_id"],
            code_challenge=d["code_challenge"],
            redirect_uri=d["redirect_uri"],
            redirect_uri_provided_explicitly=d["redirect_uri_provided_explicitly"],
            resource=d.get("resource"),
            subject="owner",
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        deleted = self.db.execute("DELETE FROM oauth_codes WHERE code_hash = ?", (_h(authorization_code.code),))
        if deleted != 1:
            raise TokenError("invalid_grant", "authorization code already used")
        return self._issue(client.client_id, authorization_code.scopes, authorization_code.resource)

    def _issue(self, client_id: str, scopes: list[str], resource: str | None) -> OAuthToken:
        now = self.clock()
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        data = json.dumps({"scopes": scopes, "resource": resource})
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO oauth_tokens (token_hash, kind, client_id, data, expires_at) VALUES (?, 'access', ?, ?, ?)",
                (_h(access), client_id, data, now + self.access_ttl_s),
            )
            c.execute(
                "INSERT INTO oauth_tokens (token_hash, kind, client_id, data, expires_at) "
                "VALUES (?, 'refresh', ?, ?, ?)",
                (_h(refresh), client_id, data, now + self.refresh_ttl_s),
            )
        return OAuthToken(
            access_token=access,
            expires_in=self.access_ttl_s,
            refresh_token=refresh,
            scope=" ".join(scopes),
        )

    # ------------------------------------------------------------------ refresh
    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> RefreshToken | None:
        rows = self.db.query(
            "SELECT client_id, data, expires_at FROM oauth_tokens WHERE token_hash = ? AND kind = 'refresh'",
            (_h(refresh_token),),
        )
        if not rows or rows[0]["client_id"] != client.client_id or rows[0]["expires_at"] < self.clock():
            return None
        d = json.loads(rows[0]["data"])
        return RefreshToken(
            token=refresh_token,
            client_id=client.client_id,
            scopes=d["scopes"],
            expires_at=int(rows[0]["expires_at"]),
            resource=d.get("resource"),
            subject="owner",
        )

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        deleted = self.db.execute(
            "DELETE FROM oauth_tokens WHERE token_hash = ? AND kind = 'refresh'", (_h(refresh_token.token),)
        )
        if deleted != 1:
            raise TokenError("invalid_grant", "refresh token already used")
        granted = [s for s in (scopes or refresh_token.scopes) if s in refresh_token.scopes] or refresh_token.scopes
        return self._issue(client.client_id, granted, refresh_token.resource)

    # ------------------------------------------------------------------ verification
    async def load_access_token(self, token: str) -> AccessToken | None:
        digest = hashlib.sha256(token.encode()).digest()
        # Constant-time comparison against every static token (no early exit).
        static_ok = False
        for h in self._static_hashes:
            static_ok |= hmac.compare_digest(digest, h)
        if static_ok:
            return AccessToken(token=token, client_id=STATIC_CLIENT_ID, scopes=[SCOPE], subject="owner")
        rows = self.db.query(
            "SELECT client_id, data, expires_at FROM oauth_tokens WHERE token_hash = ? AND kind = 'access'",
            (digest.hex(),),
        )
        if not rows or rows[0]["expires_at"] < self.clock():
            return None
        d = json.loads(rows[0]["data"])
        return AccessToken(
            token=token,
            client_id=rows[0]["client_id"],
            scopes=d["scopes"],
            expires_at=int(rows[0]["expires_at"]),
            resource=d.get("resource"),
            subject="owner",
        )

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        # Revoke everything this client holds: access and refresh tokens together.
        if token.client_id != STATIC_CLIENT_ID:
            self.db.execute("DELETE FROM oauth_tokens WHERE client_id = ?", (token.client_id,))

    def revoke_all(self) -> int:
        """Kill every OAuth grant (used by `grokzo revoke-all`). Static tokens are rotated in the environment."""
        return self.db.execute("DELETE FROM oauth_tokens") + self.db.execute("DELETE FROM oauth_codes")

    def active_grants(self) -> int:
        return self.db.query(
            "SELECT COUNT(DISTINCT client_id) AS n FROM oauth_tokens WHERE expires_at > ?", (self.clock(),)
        )[0]["n"]
