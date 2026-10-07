"""Configuration from environment variables. See .env.example for every setting."""

from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

# Redirect URIs Grok and Grok Bot are known to use (docs/GROK-CONNECTOR.md has the evidence).
GROK_REDIRECT_URIS = (
    "https://grok.com/connectors-oauth-exchange-code/",
    "https://grok.com/connectors/oauth/callback",
    "https://cursor.com/agents/mcp/oauth/callback",
)


class ConfigError(ValueError):
    pass


def _repo_url(v: str | None) -> str | None:
    if not v:
        return None
    v = v.strip().rstrip("/")
    u = urlparse(v)
    if u.scheme != "https" or not u.netloc or any(c in v for c in "\"'<> "):
        raise ConfigError("GROKZO_REPO_URL must be a plain https:// URL")
    return v


def _client_ip_header(v: str | None) -> str | None:
    if not v:
        return None
    v = v.strip().lower()
    if v not in ("x-forwarded-for", "cf-connecting-ip"):
        raise ConfigError("GROKZO_CLIENT_IP_HEADER must be x-forwarded-for or cf-connecting-ip (or empty)")
    return v


@dataclass(frozen=True)
class Settings:
    public_url: str
    secret_key: str
    owner_password: str | None
    db_path: str
    timezone: ZoneInfo
    monzo_client_id: str | None
    monzo_client_secret: str | None
    static_tokens: tuple[str, ...] = ()
    redirect_uris: tuple[str, ...] = GROK_REDIRECT_URIS
    demo: bool = False
    access_token_ttl_s: int = 3600
    refresh_token_ttl_s: int = 30 * 86400
    sync_max_age_s: int = 300
    rate_limit_per_minute: int = 120
    host: str = "0.0.0.0"  # noqa: S104 - inside a container, published to localhost by compose
    port: int = 8000
    oidc_issuer: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: str | None = None
    oidc_allowed_emails: tuple[str, ...] = ()
    oidc_required_role: str | None = None
    health_token: str | None = None
    repo_url: str | None = None  # public source repository, shown on the landing page once published
    client_ip_header: str | None = None  # "x-forwarded-for" (right-most entry) or "cf-connecting-ip"

    @property
    def is_https(self) -> bool:
        return self.public_url.startswith("https://")

    @property
    def public_host(self) -> str:
        return urlparse(self.public_url).netloc

    @property
    def mcp_url(self) -> str:
        return self.public_url.rstrip("/") + "/mcp"

    @property
    def monzo_redirect_uri(self) -> str:
        return self.public_url.rstrip("/") + "/monzo/callback"

    @property
    def monzo_configured(self) -> bool:
        return bool(self.monzo_client_id and self.monzo_client_secret)


def load(env: dict[str, str] | None = None) -> Settings:
    e = os.environ if env is None else env

    def get(name: str, default: str | None = None) -> str | None:
        v = e.get(name)
        return v if v not in (None, "") else default

    public_url = (get("GROKZO_PUBLIC_URL", "http://localhost:8000") or "").rstrip("/")
    u = urlparse(public_url)
    if u.scheme not in ("http", "https") or not u.netloc:
        raise ConfigError("GROKZO_PUBLIC_URL must be an absolute http(s) URL")
    local = u.hostname in ("localhost", "127.0.0.1", "::1")
    if u.scheme != "https" and not local:
        raise ConfigError("GROKZO_PUBLIC_URL must be https:// except for localhost")

    secret_key = get("GROKZO_SECRET_KEY")
    if not secret_key or len(secret_key) < 32:
        raise ConfigError("GROKZO_SECRET_KEY must be set (at least 32 characters; `grokzo gen-secrets`)")
    oidc_issuer = get("GROKZO_OIDC_ISSUER")
    oidc_client_id = get("GROKZO_OIDC_CLIENT_ID")
    oidc_emails = tuple(
        v.strip().lower() for v in (get("GROKZO_OIDC_ALLOWED_EMAILS", "") or "").split(",") if v.strip()
    )
    oidc_role = get("GROKZO_OIDC_REQUIRED_ROLE")
    if oidc_issuer:
        if not oidc_issuer.startswith("https://"):
            raise ConfigError("GROKZO_OIDC_ISSUER must be https://")
        if not oidc_client_id:
            raise ConfigError("GROKZO_OIDC_CLIENT_ID is required with GROKZO_OIDC_ISSUER")
        if not oidc_emails and not oidc_role:
            raise ConfigError(
                "set GROKZO_OIDC_ALLOWED_EMAILS and/or GROKZO_OIDC_REQUIRED_ROLE, or anyone in the IdP is owner"
            )
    owner_password = get("GROKZO_OWNER_PASSWORD")
    if owner_password is not None and len(owner_password) < 16:
        raise ConfigError("GROKZO_OWNER_PASSWORD must be at least 16 characters (`grokzo gen-secrets`)")
    if not owner_password and not oidc_issuer:
        raise ConfigError("set GROKZO_OWNER_PASSWORD (passphrase login) or GROKZO_OIDC_ISSUER (single sign-on)")
    health_token = get("GROKZO_HEALTH_TOKEN")
    if health_token is not None and len(health_token) < 32:
        raise ConfigError("GROKZO_HEALTH_TOKEN must be at least 32 characters")

    static_tokens = tuple(t.strip() for t in (get("GROKZO_STATIC_TOKENS", "") or "").split(",") if t.strip())
    for t in static_tokens:
        if len(t) < 32:
            raise ConfigError("every GROKZO_STATIC_TOKENS entry must be at least 32 characters")

    extra_redirects = tuple(v.strip() for v in (get("GROKZO_EXTRA_REDIRECT_URIS", "") or "").split(",") if v.strip())
    demo = (get("GROKZO_DEMO", "0") or "0").lower() in ("1", "true", "yes")
    if demo and (get("MONZO_CLIENT_ID") or get("MONZO_CLIENT_SECRET")):
        # Never let demo mode silently coexist with real bank credentials.
        raise ConfigError("GROKZO_DEMO=1 must not be combined with MONZO_CLIENT_ID/MONZO_CLIENT_SECRET; remove one")
    try:
        tz = ZoneInfo(get("GROKZO_TIMEZONE", "Europe/London") or "Europe/London")
    except Exception as ex:
        raise ConfigError("GROKZO_TIMEZONE is not a valid IANA zone") from ex

    return Settings(
        public_url=public_url,
        secret_key=secret_key,
        owner_password=owner_password,
        db_path=get("GROKZO_DB_PATH", "./data/grokzo.sqlite3") or "./data/grokzo.sqlite3",
        timezone=tz,
        monzo_client_id=get("MONZO_CLIENT_ID"),
        monzo_client_secret=get("MONZO_CLIENT_SECRET"),
        static_tokens=static_tokens,
        redirect_uris=GROK_REDIRECT_URIS + extra_redirects,
        demo=demo,
        access_token_ttl_s=int(get("GROKZO_ACCESS_TOKEN_TTL", "3600") or 3600),
        refresh_token_ttl_s=int(get("GROKZO_REFRESH_TOKEN_TTL", str(30 * 86400)) or 30 * 86400),
        sync_max_age_s=int(get("GROKZO_SYNC_MAX_AGE", "300") or 300),
        rate_limit_per_minute=int(get("GROKZO_RATE_LIMIT_PER_MINUTE", "120") or 120),
        host=get("GROKZO_HOST", "0.0.0.0") or "0.0.0.0",  # noqa: S104
        port=int(get("GROKZO_PORT", "8000") or 8000),
        oidc_issuer=oidc_issuer.rstrip("/") if oidc_issuer else None,
        oidc_client_id=oidc_client_id,
        oidc_client_secret=get("GROKZO_OIDC_CLIENT_SECRET"),
        oidc_allowed_emails=oidc_emails,
        oidc_required_role=oidc_role,
        health_token=health_token,
        client_ip_header=_client_ip_header(get("GROKZO_CLIENT_IP_HEADER")),
        repo_url=_repo_url(get("GROKZO_REPO_URL")),
    )
