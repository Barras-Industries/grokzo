"""HTTP application: MCP endpoint + OAuth + owner pages + health + landing page, as one ASGI app."""

from __future__ import annotations

import asyncio
import hmac
import logging
import os
import time
from collections import deque
from datetime import UTC, datetime, timedelta
from importlib import resources
from pathlib import Path
from typing import Any

from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from grokzo.auth.oauth import SCOPE, OwnerOAuthProvider
from grokzo.auth.owner import OIDC_COOKIE, SESSION_COOKIE, OidcConfig, OwnerAuth, Signer
from grokzo.bank.provider import BankAuthError, BankError
from grokzo.config import Settings
from grokzo.demo import DemoProvider, forget_old_demo_ids
from grokzo.mcp.tools import build_mcp
from grokzo.monzo.client import MonzoProvider
from grokzo.server import pages, site
from grokzo.server.state import AppState
from grokzo.storage.db import Database
from grokzo.storage.secrets import SecretStore
from grokzo.sync import SyncService

log = logging.getLogger("grokzo.http")
STATIC = Path(str(resources.files("grokzo.server") / "static"))
MONZO_STATE_COOKIE = "grokzo_monzo_state"
BACKFILL_WAIT_S = 300


# ----------------------------------------------------------------------------- state


def build_state(settings: Settings, provider: Any | None = None) -> AppState:
    db = Database(settings.db_path)
    if settings.demo:
        forget_old_demo_ids(db)
    if provider is None:
        if settings.demo:
            provider = DemoProvider()
        else:
            provider = MonzoProvider(
                client_id=settings.monzo_client_id or "",
                client_secret=settings.monzo_client_secret or "",
                redirect_uri=settings.monzo_redirect_uri,
                secrets_store=SecretStore(db, settings.secret_key),
            )
    oauth = OwnerOAuthProvider(
        db=db,
        public_url=settings.public_url,
        allowed_redirect_uris=settings.redirect_uris,
        static_tokens=settings.static_tokens,
        access_ttl_s=settings.access_token_ttl_s,
        refresh_ttl_s=settings.refresh_token_ttl_s,
    )
    oidc = None
    if settings.oidc_issuer:
        oidc = OidcConfig(
            issuer=settings.oidc_issuer,
            client_id=settings.oidc_client_id or "",
            client_secret=settings.oidc_client_secret,
            allowed_emails=settings.oidc_allowed_emails,
            required_role=settings.oidc_required_role,
        )
    owner = OwnerAuth(settings.secret_key, settings.public_url, settings.owner_password, oidc)
    sync = SyncService(provider, db, max_age=timedelta(seconds=settings.sync_max_age_s))
    return AppState(settings=settings, db=db, provider=provider, sync=sync, oauth=oauth, owner=owner)


# ----------------------------------------------------------------------------- middleware


def client_ip(scope: Scope, header: str | None) -> str:
    """Client IP for rate limiting. Only the one header the configured proxy sets is trusted: for
    X-Forwarded-For the right-most entry (added by our proxy; anything left of it is client-supplied)."""
    if header:
        for k, v in scope.get("headers", []):
            if k.decode().lower() == header:
                value = v.decode()
                ip = value.split(",")[-1].strip() if header == "x-forwarded-for" else value.strip()
                if ip:
                    return ip
    client = scope.get("client")
    return client[0] if client else "unknown"


class RateLimiter:
    """Sliding-window limit per (client IP, bucket)."""

    def __init__(self) -> None:
        self._hits: dict[tuple[str, str], deque[float]] = {}

    def allow(self, ip: str, bucket: str, limit: int, window_s: float = 60.0) -> bool:
        now = time.monotonic()
        q = self._hits.setdefault((ip, bucket), deque())
        while q and q[0] < now - window_s:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        if len(self._hits) > 10_000:  # bound memory under abuse
            self._hits = {k: v for k, v in self._hits.items() if v}
        return True


SENSITIVE_AUTH_PATHS = ("/owner/login", "/token", "/register", "/authorize", "/oauth/consent", "/monzo/")
PUBLIC_SITE_PATHS = (*site.PUBLIC_PAGES, "/robots.txt", "/sitemap.xml")
PUBLIC_CACHE = {"cache-control": "public, max-age=300"}


def _host(scope: Scope) -> str:
    for k, v in scope.get("headers", []):
        if k == b"host":
            return v.decode("latin-1").strip().lower()
    return ""


class EdgeMiddleware:
    """Rate limiting, security headers and privacy-preserving access logs (method, path, status, ms)."""

    def __init__(self, app: ASGIApp, state: AppState) -> None:
        self.app = app
        self.state = state
        self.limiter = RateLimiter()
        s = state.settings
        self.ip_header = s.client_ip_header
        self.hsts = s.is_https
        self.hosts = {s.public_host.lower(), f"localhost:{s.port}", f"127.0.0.1:{s.port}"}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")
        ip = client_ip(scope, self.ip_header)
        limit = self.state.settings.rate_limit_per_minute
        bucket = "auth" if path.startswith(SENSITIVE_AUTH_PATHS) else "mcp" if path.startswith("/mcp") else "web"
        if bucket == "auth":
            limit = max(10, limit // 4)
        if path not in ("/healthz",) and not self.limiter.allow(ip, bucket, limit):
            resp = JSONResponse({"error": "rate_limited"}, status_code=429, headers={"Retry-After": "60"})
            await resp(scope, receive, send)
            self.state.metrics.http_request(429)
            log.warning("rate limited bucket=%s", bucket)
            return

        if path in PUBLIC_SITE_PATHS and _host(scope) not in self.hosts:
            # Same rule as the MCP transport's DNS-rebinding check: serve the site only under its own name.
            resp = Response("Misdirected request", status_code=421, media_type="text/plain")
            await resp(scope, receive, send)
            self.state.metrics.http_request(421)
            return

        if path.startswith("/mcp"):
            scope = _normalise_bearer(scope)

        started = time.monotonic()
        status_holder = {"status": 500}

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                headers = list(message.get("headers", []))
                names = {k.lower() for k, _ in headers}

                def add(name: bytes, value: bytes) -> None:
                    if name not in names:
                        headers.append((name, value))

                add(b"x-content-type-options", b"nosniff")
                add(b"referrer-policy", b"no-referrer")
                add(b"x-frame-options", b"DENY")
                add(b"permissions-policy", b"camera=(), microphone=(), geolocation=(), interest-cohort=()")
                add(b"cross-origin-opener-policy", b"same-origin")
                if path in PUBLIC_SITE_PATHS or path.startswith("/assets/"):
                    add(
                        b"content-security-policy",
                        b"default-src 'none'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                        b"font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
                    )
                elif not path.startswith("/mcp"):
                    add(
                        b"content-security-policy",
                        b"default-src 'none'; style-src 'unsafe-inline'; font-src 'self'; form-action 'self' https:; "
                        b"base-uri 'none'; frame-ancestors 'none'",
                    )
                    add(b"cache-control", b"no-store")
                if self.hsts:
                    add(b"strict-transport-security", b"max-age=63072000; includeSubDomains")
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            status = status_holder["status"]
            self.state.metrics.http_request(status)
            if path != "/healthz":
                # Path only. Never query strings (OAuth codes, states) or bodies.
                log.info("%s %s %d %dms", scope.get("method"), path, status, (time.monotonic() - started) * 1000)


# ----------------------------------------------------------------------------- app


def create_app(settings: Settings, provider: Any | None = None) -> tuple[Any, AppState]:
    state = build_state(settings, provider)
    s = settings
    auth = AuthSettings(
        issuer_url=s.public_url,
        resource_server_url=s.mcp_url,
        service_documentation_url="https://grokzo.com/",
        client_registration_options=ClientRegistrationOptions(
            enabled=True, valid_scopes=[SCOPE], default_scopes=[SCOPE]
        ),
        revocation_options=RevocationOptions(enabled=True),
        required_scopes=None,
        validate_token_resource=False,  # tokens are only ever issued for this one resource
    )
    mcp = build_mcp(state, auth_server_provider=state.oauth, auth=auth)
    owner: OwnerAuth = state.owner
    monzo_state = Signer(s.secret_key, "monzo-state")

    def set_cookie(resp: Response, name: str, value: str, max_age: int) -> None:
        resp.set_cookie(
            name, value, max_age=max_age, httponly=True, secure=owner.secure_cookies, samesite="lax", path="/"
        )

    def owner_session(request: Request) -> dict | None:
        return owner.session(request.cookies.get(SESSION_COOKIE))

    def require_owner(request: Request) -> Response | None:
        if owner_session(request) is None:
            nxt = request.url.path + (f"?{request.url.query}" if request.url.query else "")
            return RedirectResponse(f"/owner/login?next={_q(nxt)}", status_code=303)
        return None

    # ---------------------------------------------------------------- landing + health
    landing_html = render_landing(s.repo_url)
    site_pages = {
        "/docs": site.render_docs(s.repo_url),
        "/privacy": site.render_privacy(s.repo_url),
        "/security": site.render_security(s.repo_url),
    }
    robots = site.robots_txt(s.public_url)
    sitemap = site.sitemap_xml(s.public_url)

    @mcp.custom_route("/", methods=["GET"], include_in_schema=False)
    async def landing(request: Request) -> Response:
        return HTMLResponse(landing_html, headers=PUBLIC_CACHE)

    async def site_page(request: Request) -> Response:
        return HTMLResponse(site_pages[request.url.path], headers=PUBLIC_CACHE)

    for path in site_pages:
        mcp.custom_route(path, methods=["GET"], include_in_schema=False)(site_page)

    @mcp.custom_route("/robots.txt", methods=["GET"], include_in_schema=False)
    async def robots_txt(request: Request) -> Response:
        return Response(robots, media_type="text/plain", headers=PUBLIC_CACHE)

    @mcp.custom_route("/sitemap.xml", methods=["GET"], include_in_schema=False)
    async def sitemap_xml(request: Request) -> Response:
        return Response(sitemap, media_type="application/xml", headers=PUBLIC_CACHE)

    @mcp.custom_route("/assets/{name:path}", methods=["GET"], include_in_schema=False)
    async def assets(request: Request) -> Response:
        name = request.path_params["name"]
        target = (STATIC / "assets" / name).resolve()
        if not str(target).startswith(str((STATIC / "assets").resolve()) + "/") or not target.is_file():
            return Response(status_code=404)
        return FileResponse(target, headers={"cache-control": "public, max-age=86400"})

    @mcp.custom_route("/healthz", methods=["GET"], include_in_schema=False)
    async def healthz(request: Request) -> Response:
        try:
            state.db.query("SELECT 1")
        except Exception:
            return JSONResponse({"status": "unhealthy"}, status_code=503)
        return JSONResponse({"status": "ok"})

    @mcp.custom_route("/.well-known/oauth-protected-resource", methods=["GET"], include_in_schema=False)
    async def prm_root(request: Request) -> Response:
        # RFC 9728 puts this at /.well-known/oauth-protected-resource/mcp (served by the SDK); some clients only
        # look at the root, so serve the same document here.
        return JSONResponse(
            {
                "resource": s.mcp_url,
                "authorization_servers": [s.public_url],
                "scopes_supported": [SCOPE],
                "bearer_methods_supported": ["header"],
                "resource_name": "Grokzo (read-only Monzo)",
            },
            headers={"cache-control": "public, max-age=3600"},
        )

    @mcp.custom_route("/health", methods=["GET"], include_in_schema=False)
    async def health(request: Request) -> Response:
        authz = request.headers.get("authorization", "")
        token = authz[7:] if authz.lower().startswith("bearer ") else ""
        allowed = owner_session(request) is not None
        if token and s.health_token and hmac.compare_digest(token, s.health_token):
            allowed = True
        if token and not allowed and (at := await state.oauth.load_access_token(token)) is not None:
            allowed = at.client_id == "static-token"
        if not allowed:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return JSONResponse(await health_report(state))

    # ---------------------------------------------------------------- owner sign-in
    @mcp.custom_route("/owner/login", methods=["GET", "POST"], include_in_schema=False)
    async def owner_login(request: Request) -> Response:
        ip = client_ip(request.scope, s.client_ip_header)
        if request.method == "GET":
            nxt = _safe_next(request.query_params.get("next"))
            if owner.mode == "oidc":
                url, cookie = await owner.oidc_start(nxt)
                resp = RedirectResponse(url, status_code=303)
                set_cookie(resp, OIDC_COOKIE, cookie, 600)
                return resp
            return HTMLResponse(pages.login_page(nxt, blocked=owner.throttle.blocked(ip)))
        form = await request.form()
        nxt = _safe_next(str(form.get("next") or "/"))
        if owner.mode != "passphrase":
            return Response(status_code=405)
        if owner.throttle.blocked(ip):
            return HTMLResponse(pages.login_page(nxt, blocked=True), status_code=429)
        if not owner.check_password(str(form.get("password") or "")):
            owner.throttle.failed(ip)
            log.warning("owner login failed")
            return HTMLResponse(pages.login_page(nxt, error="That passphrase is not right."), status_code=401)
        resp = RedirectResponse(nxt, status_code=303)
        set_cookie(resp, SESSION_COOKIE, owner.issue_session("owner"), 900)
        log.info("owner signed in (passphrase)")
        return resp

    @mcp.custom_route("/owner/callback", methods=["GET"], include_in_schema=False)
    async def owner_callback(request: Request) -> Response:
        if owner.mode != "oidc":
            return Response(status_code=404)
        code, st = request.query_params.get("code"), request.query_params.get("state")
        if not code or not st:
            return HTMLResponse(pages.message_page("Sign-in failed", "Missing code or state.", ok=False), 400)
        try:
            who, nxt = await owner.oidc_finish(code, st, request.cookies.get(OIDC_COOKIE))
        except PermissionError as e:
            log.warning("owner OIDC sign-in refused")
            return HTMLResponse(pages.message_page("Sign-in refused", str(e), ok=False), status_code=403)
        except Exception:
            log.exception("owner OIDC sign-in error")
            return HTMLResponse(pages.message_page("Sign-in failed", "Try again.", ok=False), status_code=502)
        resp = RedirectResponse(_safe_next(nxt), status_code=303)
        set_cookie(resp, SESSION_COOKIE, owner.issue_session(who), 900)
        resp.delete_cookie(OIDC_COOKIE, path="/")
        log.info("owner signed in (oidc)")
        return resp

    @mcp.custom_route("/owner/logout", methods=["POST", "GET"], include_in_schema=False)
    async def owner_logout(request: Request) -> Response:
        resp = HTMLResponse(pages.message_page("Signed out", "Your owner session has ended."))
        resp.delete_cookie(SESSION_COOKIE, path="/")
        return resp

    # ---------------------------------------------------------------- OAuth consent
    @mcp.custom_route("/oauth/consent", methods=["GET", "POST"], include_in_schema=False)
    async def consent(request: Request) -> Response:
        if (r := require_owner(request)) is not None:
            return r
        cookie = request.cookies.get(SESSION_COOKIE, "")
        sess = owner_session(request) or {}
        if request.method == "GET":
            rid = request.query_params.get("request", "")
            p = state.oauth.pending(rid)
            if p is None:
                return HTMLResponse(
                    pages.message_page("Request expired", "Start the connection again from Grok.", ok=False), 400
                )
            return HTMLResponse(
                pages.consent_page(
                    p.client_name or p.client_id,
                    p.redirect_uri,  # already checked against the allowlist and the client's registration
                    rid,
                    owner.csrf_token(cookie, f"consent:{rid}"),
                    sess.get("sub", "owner") if owner.mode == "oidc" else "the owner (passphrase sign-in)",
                )
            )
        form = await request.form()
        rid = str(form.get("request") or "")
        if not owner.check_csrf(cookie, f"consent:{rid}", str(form.get("csrf") or "")):
            return HTMLResponse(pages.message_page("Refused", "Form expired. Try again.", ok=False), 403)
        if form.get("decision") == "approve":
            url = state.oauth.approve(rid)
            log.info("oauth consent approved")
        else:
            url = state.oauth.deny(rid)
            log.info("oauth consent denied")
        if url is None:
            return HTMLResponse(pages.message_page("Request expired", "Start again from Grok.", ok=False), 400)
        return RedirectResponse(url, status_code=303)

    # ---------------------------------------------------------------- Monzo connection
    @mcp.custom_route("/monzo/connect", methods=["GET", "POST"], include_in_schema=False)
    async def monzo_connect(request: Request) -> Response:
        if (r := require_owner(request)) is not None:
            return r
        cookie = request.cookies.get(SESSION_COOKIE, "")
        if request.method == "GET":
            return HTMLResponse(
                pages.monzo_page(
                    await monzo_status(state), owner.csrf_token(cookie, "monzo"), s.monzo_configured, s.demo
                )
            )
        form = await request.form()
        if not owner.check_csrf(cookie, "monzo", str(form.get("csrf") or "")):
            return HTMLResponse(pages.message_page("Refused", "Form expired. Try again.", ok=False), 403)
        if s.demo or not s.monzo_configured:
            return RedirectResponse("/monzo/connect", status_code=303)
        st = MonzoProvider.new_state()
        resp = RedirectResponse(state.provider.authorize_url(st), status_code=303)
        set_cookie(resp, MONZO_STATE_COOKIE, monzo_state.dumps({"s": st, "exp": time.time() + 900}), 900)
        return resp

    @mcp.custom_route("/monzo/callback", methods=["GET"], include_in_schema=False)
    async def monzo_callback(request: Request) -> Response:
        if (r := require_owner(request)) is not None:
            return r
        expected = monzo_state.loads(request.cookies.get(MONZO_STATE_COOKIE))
        got = request.query_params.get("state", "")
        code = request.query_params.get("code")
        if not expected or not code or not hmac.compare_digest(expected["s"], got):
            return HTMLResponse(pages.message_page("Monzo connection failed", "State mismatch.", ok=False), 400)
        try:
            await state.provider.exchange_code(code)
        except BankError as e:
            return HTMLResponse(pages.message_page("Monzo connection failed", str(e), ok=False), 502)
        start_backfill(state)
        resp = HTMLResponse(
            pages.message_page(
                "Now approve in the Monzo app",
                "Open the Monzo app and approve Grokzo now. As soon as you do, Grokzo imports your full transaction "
                "history (Monzo allows this only in the first 5 minutes). Then check /monzo/connect.",
            )
        )
        resp.delete_cookie(MONZO_STATE_COOKIE, path="/")
        log.info("monzo tokens stored; waiting for in-app approval")
        return resp

    transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[s.public_host, f"localhost:{s.port}", f"127.0.0.1:{s.port}"],
        allowed_origins=[s.public_url, "https://grok.com", "https://cursor.com"],
    )
    app = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        transport_security=transport_security,
        host=s.host,
    )
    return EdgeMiddleware(app, state), state


def render_landing(repo_url: str | None) -> str:
    """Fill the landing page's source-code slots. Until a public repository exists, say so instead of linking."""
    from html import escape

    html = (STATIC / "index.html").read_text(encoding="utf-8")
    if repo_url:
        r = escape(repo_url, quote=True)
        values = {
            "CODE_URL": r,
            "REPO_CLONE": r + ".git",
            "SOURCE_LINE": "Self-hosted. SQLite-backed. MIT licensed. Source code and setup instructions on "
            f'<a href="{r}">GitHub</a>.',
            "SECURITY_DOC_ITEM": f'See the <a href="{r}/blob/main/docs/SECURITY.md">security documentation</a> '
            "for credential storage, logging and limitations.",
        }
    else:
        values = {
            "CODE_URL": "#start",
            "REPO_CLONE": "&lt;repository not yet published&gt;",
            "SOURCE_LINE": "Self-hosted. SQLite-backed. MIT licensed. The source repository is not public yet.",
            "SECURITY_DOC_ITEM": "Credential storage, logging and limitations are described in the security "
            "documentation in the source repository (not public yet).",
        }
    values["NAV"] = site.nav(repo_url)
    values["FOOTER"] = site.footer(repo_url)
    for key, value in values.items():
        html = html.replace("{{" + key + "}}", value)
    return html


def _normalise_bearer(scope: Scope) -> Scope:
    """Accept `Authorization: <token>` as well as `Authorization: Bearer <token>` on /mcp.

    The xAI API's remote MCP `authorization` field may send the token without the scheme; the token is still
    verified the same way."""
    headers = list(scope.get("headers", []))
    for i, (k, v) in enumerate(headers):
        if k.lower() == b"authorization":
            val = v.strip()
            if val and b" " not in val:
                headers[i] = (k, b"Bearer " + val)
                return {**scope, "headers": headers}
            return scope
    return scope


def _q(v: str) -> str:
    from urllib.parse import quote

    return quote(v, safe="")


def _safe_next(v: str | None) -> str:
    # Only local paths: no scheme, no host, no protocol-relative URLs.
    if not v or not v.startswith("/") or v.startswith("//") or "\\" in v:
        return "/monzo/connect"
    return v


# ----------------------------------------------------------------------------- Monzo status and backfill


async def monzo_status(state: AppState) -> dict[str, Any]:
    if state.settings.demo:
        return {"mode": "demo", "transactions stored": state.db.stats()["transactions"]}
    p = state.provider
    info = p.token_info() if hasattr(p, "token_info") else {}
    out: dict[str, Any] = {"connected": "yes" if info.get("connected") else "no"}
    if info.get("connected"):
        out["authorised at"] = info.get("authorised_at")
        out["refresh token"] = "yes" if info.get("has_refresh_token") else "no"
        try:
            await p.accounts()
            out["access"] = "approved"
        except BankAuthError:
            out["access"] = "waiting for approval in the Monzo app (or re-approval)"
        except BankError as e:
            out["access"] = f"error: {e}"
    st = state.db.stats()
    out["transactions stored"] = st["transactions"]
    out["history from"] = (st["oldest"] or "")[:10] or "-"
    out["last full import"] = state.db.get_meta("last_full_backfill") or "never"
    out["import status"] = state.backfill.get("status", "-")
    return out


def start_backfill(state: AppState) -> None:
    async def run() -> None:
        state.backfill = {"status": "waiting for approval in the Monzo app"}
        deadline = time.monotonic() + BACKFILL_WAIT_S
        while time.monotonic() < deadline:
            try:
                state.sync._accounts = None  # force a fresh account list
                await state.provider.accounts()
                break
            except BankAuthError:
                await asyncio.sleep(3)
            except BankError:
                await asyncio.sleep(5)
        else:
            state.backfill = {"status": "gave up waiting for approval; reconnect to import full history"}
            log.warning("backfill: approval not seen within %ss", BACKFILL_WAIT_S)
            return
        state.backfill = {"status": "importing full history"}
        try:
            res = await state.sync.backfill()
            state.backfill = {"status": f"done: {res.inserted} new, {res.updated} updated", "at": _now()}
        except BankError as e:
            state.backfill = {"status": f"failed: {e}"}
            log.warning("backfill failed: %s", type(e).__name__)

    task = asyncio.get_running_loop().create_task(run())
    state.backfill["task"] = task


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


async def health_report(state: AppState) -> dict[str, Any]:
    db_ok = True
    try:
        st = state.db.stats()
    except Exception:
        db_ok, st = False, {}
    monzo: dict[str, Any]
    if state.settings.demo:
        monzo = {"mode": "demo", "healthy": True}
    else:
        info = state.provider.token_info()
        monzo = {"mode": "monzo", **info}
        if info.get("connected"):
            try:
                await state.provider.whoami()
                await state.sync.accounts()
                monzo["healthy"] = True
            except BankError as e:
                monzo["healthy"] = False
                monzo["problem"] = str(e)
        else:
            monzo["healthy"] = False
    last = state.sync.last_sync()
    return {
        "status": "ok" if db_ok and monzo.get("healthy") else "degraded",
        "version": state.version,
        "build_commit": os.environ.get("GROKZO_BUILD_COMMIT", "unknown"),
        "mode": "demo" if state.settings.demo else "monzo",
        "monzo": monzo,
        "sync": {
            "last_success": last.isoformat(timespec="seconds") if last else None,
            "last_error": state.db.get_meta("last_sync_error"),
            "last_full_backfill": state.db.get_meta("last_full_backfill"),
            "backfill": {k: v for k, v in state.backfill.items() if k != "task"},
        },
        "database": {
            "ok": db_ok,
            "transactions_stored": st.get("transactions"),
            "history_from": (st.get("oldest") or "")[:10] or None,
        },
        "auth": {
            "owner_login": state.owner.mode,
            "active_oauth_clients": state.oauth.active_grants(),
            "static_tokens_configured": len(state.settings.static_tokens),
        },
        "requests": state.metrics.snapshot(),
    }
