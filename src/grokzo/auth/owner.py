"""Who is the owner? A short-lived signed session for the few human-facing pages.

The owner must sign in to approve a Grok connection (OAuth consent) and to connect Monzo. Two modes:

- **OIDC** (recommended when you have an identity provider; Barras uses https://auth.barrasindustries.com):
  authorization code + PKCE against GROKZO_OIDC_ISSUER, ID token verified against the issuer's JWKS, then the
  user must match GROKZO_OIDC_ALLOWED_EMAILS and/or hold GROKZO_OIDC_REQUIRED_ROLE.
- **Passphrase** (default for self-hosters): GROKZO_OWNER_PASSWORD typed on the login page, rate limited.

The session is an HMAC-signed cookie valid for 15 minutes. It is never accepted on the MCP endpoint.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from collections import deque
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt

SESSION_COOKIE = "grokzo_owner"
OIDC_COOKIE = "grokzo_oidc"
SESSION_TTL_S = 900


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class Signer:
    def __init__(self, secret_key: str, purpose: str) -> None:
        self._key = hashlib.sha256(f"grokzo-{purpose}-v1:{secret_key}".encode()).digest()

    def dumps(self, payload: dict[str, Any]) -> str:
        body = _b64(json.dumps(payload, separators=(",", ":")).encode())
        sig = _b64(hmac.new(self._key, body.encode(), hashlib.sha256).digest())
        return f"{body}.{sig}"

    def loads(self, token: str | None, now: float | None = None) -> dict[str, Any] | None:
        if not token or token.count(".") != 1:
            return None
        body, sig = token.split(".")
        good = _b64(hmac.new(self._key, body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, good):
            return None
        try:
            payload = json.loads(_unb64(body))
        except ValueError:
            return None
        if payload.get("exp", 0) < (now or time.time()):
            return None
        return payload


class LoginThrottle:
    """At most `per_ip` failures per IP per window, and `global_max` failures overall per window."""

    def __init__(self, per_ip: int = 5, global_max: int = 20, window_s: int = 900) -> None:
        self.per_ip, self.global_max, self.window_s = per_ip, global_max, window_s
        self._fails: dict[str, deque[float]] = {}
        self._all: deque[float] = deque()

    def _trim(self, q: deque[float], now: float) -> None:
        while q and q[0] < now - self.window_s:
            q.popleft()

    def blocked(self, ip: str, now: float | None = None) -> bool:
        now = now or time.time()
        q = self._fails.get(ip, deque())
        self._trim(q, now)
        self._trim(self._all, now)
        return len(q) >= self.per_ip or len(self._all) >= self.global_max

    def failed(self, ip: str, now: float | None = None) -> None:
        now = now or time.time()
        self._fails.setdefault(ip, deque()).append(now)
        self._all.append(now)


@dataclass
class OidcConfig:
    issuer: str
    client_id: str
    client_secret: str | None
    allowed_emails: tuple[str, ...]
    required_role: str | None  # "<client>:<role>" (Keycloak resource_access) or a realm role name


class OwnerAuth:
    def __init__(
        self,
        secret_key: str,
        public_url: str,
        owner_password: str | None,
        oidc: OidcConfig | None = None,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self.public_url = public_url.rstrip("/")
        self.secure_cookies = public_url.startswith("https://")
        self._sessions = Signer(secret_key, "owner-session")
        self._oidc_state = Signer(secret_key, "oidc-state")
        self._csrf_key = hashlib.sha256(f"grokzo-csrf-v1:{secret_key}".encode()).digest()
        self._pw_hash = hashlib.sha256(owner_password.encode()).digest() if owner_password else None
        self.oidc = oidc
        self._http = http or httpx.AsyncClient(timeout=10.0)
        self._discovery: dict[str, Any] | None = None
        self._jwks: jwt.PyJWKClient | None = None
        self.throttle = LoginThrottle()

    @property
    def mode(self) -> str:
        return "oidc" if self.oidc else "passphrase"

    # ------------------------------------------------------------------ session
    def issue_session(self, subject: str) -> str:
        return self._sessions.dumps({"sub": subject, "exp": time.time() + SESSION_TTL_S, "n": secrets.token_hex(8)})

    def session(self, cookie: str | None) -> dict[str, Any] | None:
        return self._sessions.loads(cookie)

    def csrf_token(self, cookie: str, purpose: str) -> str:
        return _b64(hmac.new(self._csrf_key, f"{cookie}|{purpose}".encode(), hashlib.sha256).digest())

    def check_csrf(self, cookie: str | None, purpose: str, token: str | None) -> bool:
        return bool(cookie and token) and hmac.compare_digest(self.csrf_token(cookie, purpose), token or "")  # type: ignore[arg-type]

    # ------------------------------------------------------------------ passphrase
    def check_password(self, candidate: str) -> bool:
        if self._pw_hash is None:
            return False
        return hmac.compare_digest(hashlib.sha256(candidate.encode()).digest(), self._pw_hash)

    # ------------------------------------------------------------------ OIDC
    @property
    def redirect_uri(self) -> str:
        return f"{self.public_url}/owner/callback"

    async def _disco(self) -> dict[str, Any]:
        if self._discovery is None:
            assert self.oidc
            r = await self._http.get(self.oidc.issuer.rstrip("/") + "/.well-known/openid-configuration")
            r.raise_for_status()
            d = r.json()
            if d.get("issuer") != self.oidc.issuer.rstrip("/"):
                raise RuntimeError("OIDC discovery issuer mismatch")
            self._discovery = d
            self._jwks = jwt.PyJWKClient(d["jwks_uri"], cache_keys=True, lifespan=3600)
        return self._discovery

    async def oidc_start(self, next_path: str) -> tuple[str, str]:
        """Returns (authorize URL, signed state cookie)."""
        assert self.oidc
        d = await self._disco()
        verifier = secrets.token_urlsafe(48)
        state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        challenge = _b64(hashlib.sha256(verifier.encode()).digest())
        cookie = self._oidc_state.dumps(
            {"s": state, "n": nonce, "v": verifier, "next": next_path, "exp": time.time() + 600}
        )
        q = {
            "client_id": self.oidc.client_id,
            "response_type": "code",
            "redirect_uri": self.redirect_uri,
            "scope": "openid email profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        return d["authorization_endpoint"] + "?" + urlencode(q), cookie

    async def oidc_finish(self, code: str, state: str, cookie: str | None) -> tuple[str, str]:
        """Validate the callback. Returns (subject email, next path). Raises PermissionError on any failure."""
        assert self.oidc
        st = self._oidc_state.loads(cookie)
        if not st or not hmac.compare_digest(st["s"], state):
            raise PermissionError("login state mismatch; start again")
        d = await self._disco()
        form = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.redirect_uri,
            "client_id": self.oidc.client_id,
            "code_verifier": st["v"],
        }
        if self.oidc.client_secret:
            form["client_secret"] = self.oidc.client_secret
        r = await self._http.post(d["token_endpoint"], data=form)
        if r.status_code != 200:
            raise PermissionError("identity provider rejected the login")
        tok = r.json()
        assert self._jwks
        id_key = self._jwks.get_signing_key_from_jwt(tok["id_token"]).key
        claims = jwt.decode(
            tok["id_token"],
            id_key,
            algorithms=["RS256", "ES256", "PS256"],
            audience=self.oidc.client_id,
            issuer=d["issuer"],
            options={"require": ["exp", "iat", "sub"]},
        )
        if not hmac.compare_digest(str(claims.get("nonce", "")), st["n"]):
            raise PermissionError("login nonce mismatch")
        email = str(claims.get("email") or "").lower()
        if self.oidc.allowed_emails and (
            email not in self.oidc.allowed_emails or not claims.get("email_verified", True)
        ):
            raise PermissionError("this account is not the owner of this Grokzo")
        if self.oidc.required_role:
            at_key = self._jwks.get_signing_key_from_jwt(tok["access_token"]).key
            at = jwt.decode(
                tok["access_token"],
                at_key,
                algorithms=["RS256", "ES256", "PS256"],
                issuer=d["issuer"],
                options={"verify_aud": False, "require": ["exp"]},
            )
            if at.get("azp") != self.oidc.client_id or not _has_role(at, self.oidc.required_role):
                raise PermissionError("this account lacks the Grokzo access role")
        return email or str(claims["sub"]), st.get("next") or "/"


def _has_role(claims: dict[str, Any], role: str) -> bool:
    if ":" in role:
        client, r = role.split(":", 1)
        return r in ((claims.get("resource_access") or {}).get(client) or {}).get("roles", [])
    return role in (claims.get("realm_access") or {}).get("roles", [])
