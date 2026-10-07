# Threat model

Grokzo exposes bank data to the internet on purpose, so that Grok can read it. This document says what is protected,
from whom, how, and what is left over. Reviewed 2026-10-06 against commit state of `feat/mvp`.

## Assets

| Asset | Where | Why it matters |
| --- | --- | --- |
| Transaction history, balances, pots | SQLite (`transactions` table, plaintext); live Monzo API | Financial privacy |
| Monzo access and refresh tokens | SQLite `secrets`, Fernet-encrypted | A stolen Monzo token can read the account and, outside Grokzo, call Monzo's other endpoints |
| Grokzo OAuth access and refresh tokens | Held by Grok; SQLite stores SHA-256 hashes only | Bearer access to all tools |
| Static bearer tokens | `.env` (`GROKZO_STATIC_TOKENS`); held by Grok Bot or scripts | Same as above, no expiry |
| `GROKZO_SECRET_KEY`, `GROKZO_OWNER_PASSWORD`, `MONZO_CLIENT_SECRET`, OIDC client secret | `.env` only | Key to everything else |
| The consent step | `/oauth/consent` | The single point where a new client gains access |

### Credential storage: verified versus reused

Two kinds of credential live on the server and are stored differently, because they are used differently:

- **Credentials Grokzo verifies** (OAuth access and refresh tokens and authorisation codes it issued to Grok): only a
  SHA-256 hash is stored, because Grokzo never needs the original, only to compare. A database leak does not reveal
  them. Static bearer tokens are in `.env` in plain text and compared by hash in memory.
- **Credentials Grokzo reuses** (the Monzo access and refresh tokens): Monzo needs the actual token on every API
  request, so these cannot be hashed. They are encrypted with Fernet using a key derived from `GROKZO_SECRET_KEY`. A
  database copy alone does not reveal them; the database plus the `.env` does. Anyone holding a live Monzo token
  could call Monzo endpoints outside Grokzo, including ones Grokzo's allowlist blocks.

## Actors

1. Internet attacker with no credentials.
2. An attacker who registers their own MCP client via dynamic registration.
3. Prompt injection: text controlled by third parties (merchant names, payment references, counterparty names,
   transaction notes) reaching Grok in tool results.
4. Someone who takes over the owner's Grok or X account.
5. Someone who compromises the server or the container.
6. Someone who obtains a backup.
7. Someone with access to logs (hosting provider, log shipping, a support request).

## Mitigations

| Threat | Mitigation | Code |
| --- | --- | --- |
| Unauthenticated access to tools | Every `/mcp` request needs a valid bearer token; 401 with RFC 9728 metadata otherwise | MCP SDK `RequireAuthMiddleware`, `auth/oauth.py: load_access_token` |
| Rogue client registration (2) | Registration only accepts redirect URIs from the allowlist (Grok, Grok Bot, plus `GROKZO_EXTRA_REDIRECT_URIS`); codes are only issued after the owner signs in and presses Approve; registrations capped at 50 | `auth/oauth.py: register_client, authorize, approve` |
| Authorisation code theft | PKCE S256 required by the SDK; codes are 256-bit, single use, 5-minute lifetime, stored hashed; redirect URI re-checked | `auth/oauth.py`, SDK token handler |
| Token theft from the database | Access and refresh tokens stored as SHA-256; refresh tokens rotate and are single use; access tokens expire after 1 hour | `auth/oauth.py: _issue, exchange_refresh_token` |
| Guessing the owner passphrase | 16+ characters required; 5 failures per IP and 20 overall per 15 minutes; constant-time compare; auth endpoints rate limited at a quarter of the normal rate | `auth/owner.py: LoginThrottle`, `server/app.py: EdgeMiddleware` |
| CSRF on consent and Monzo connect | Per-session HMAC CSRF token in the form; `SameSite=Lax`, `HttpOnly`, `Secure` (on https) session cookie valid 15 minutes | `auth/owner.py`, `server/app.py` |
| Open redirect after sign-in | `next` must be a local path; anything else goes to `/monzo/connect` | `server/app.py: _safe_next` |
| Monzo OAuth CSRF | Random `state` in a signed, 15-minute cookie, compared in constant time; callback also requires the owner session | `server/app.py: monzo_connect, monzo_callback` |
| OIDC login forgery | PKCE, `state` and `nonce` in a signed cookie; ID token signature checked against the issuer's JWKS, `iss`, `aud`, `exp`; email allowlist and/or role in a verified access token | `auth/owner.py: oidc_finish` |
| DNS rebinding and cross-site calls | MCP transport checks `Host` against `GROKZO_PUBLIC_URL` and `Origin` against an allowlist | `server/app.py: TransportSecuritySettings` |
| Clickjacking and content injection | `X-Frame-Options: DENY`, CSP with `frame-ancestors 'none'`, `nosniff`, `no-referrer`, HSTS on https; all HTML output escaped | `server/app.py: EdgeMiddleware`, `server/pages.py` |
| Money movement | No tool can request it; the provider protocol has no write methods; the Monzo HTTP transport allows only `GET /ping/whoami`, `/accounts`, `/balance`, `/pots`, `/transactions`, `/transactions/tx_*` and `POST /oauth2/token`, and raises before anything else is sent | `monzo/guard.py`, `tests/test_monzo_client.py` |
| Abuse and resource exhaustion | Per-IP sliding-window limits; 512 MB container limit; tool result sizes capped (`limit` ≤ 200, aggregation groups capped) | `server/app.py`, `mcp/tools.py` |
| Malformed input | Pydantic validation of every tool argument (types, ranges, `tx_` id pattern, query length); dates parsed strictly; amounts parsed with `Decimal` | `mcp/tools.py`, `transactions/periods.py`, `money.py` |
| Log leakage (7) | Access log is method, path, status, ms (no query strings or bodies); tool log is name and ms; httpx loggers silenced; Monzo errors never include response bodies; Caddy access log disabled | `server/app.py`, `cli.py`, `monzo/client.py`, `tests/test_storage_privacy.py` |
| Backup leakage (6) | Monzo tokens encrypted with a key that is not in the database; docs require encrypting backups | `storage/secrets.py`, [DEPLOYMENT.md](DEPLOYMENT.md) |
| Container breakout impact (5) | Non-root user, read-only root FS, all capabilities dropped, `no-new-privileges`, no published ports except the proxy's | `Dockerfile`, compose files |
| Vulnerable dependencies | Locked with `uv.lock`; `pip-audit` runs in CI (`azure-pipelines.yml`) | |

## Residual risks

- **Grok and xAI receive your data.** Every tool result is sent to Grok, and therefore processed by xAI under its
  terms. Asking "show me all transactions this year" sends up to 200 transactions to xAI. This is inherent to the
  product.
- **Prompt injection (3).** A merchant name or a payment reference written by someone else ends up in Grok's context.
  Because Grokzo has no write tools, the worst a successful injection can do through Grokzo is make Grok misreport
  your data or call more read tools. It cannot move money. It could still try to get Grok to repeat data elsewhere
  if Grok has other connectors with write access; keep that in mind when combining connectors.
- **The consent page is the trust root.** If the owner passphrase leaks, or the owner approves a request they did not
  start, the attacker's client gets full read access. The consent page names the client and the domain it returns
  to; approve only when you just started a connection. `grokzo revoke-all` removes every grant.
- **A compromised Grok or X account (4)** can use the existing connection. Revoke with `grokzo revoke-all`.
- **The Monzo token is not scope-limited.** Grokzo refuses to call anything but reads, but the token Monzo issues is
  the same one that could, in other software, call pot deposit and withdrawal endpoints. Anyone who obtains both the
  database and `GROKZO_SECRET_KEY`, or who controls the running server, has that token. Server hardening and the
  secrecy of `.env` matter.
- **Transaction history is plaintext in SQLite.** Disk encryption on the host and encrypted backups are the defence.
- **Single machine.** No high availability; if the server is down, Grok cannot answer.
- **Pending OAuth requests live in memory** for 10 minutes and are lost on restart (harmless, the user starts again).
- **Proxy trust.** `GROKZO_CLIENT_IP_HEADER` names the one header trusted for client IPs (`x-forwarded-for`, right-most
  entry, or `cf-connecting-ip`). That is correct only when the proxy is the sole path to the app. Client-supplied
  values to the left of the proxy's own `X-Forwarded-For` entry are ignored.

## What Grok receives

Only what a tool returns. Grokzo never sends the Monzo token, sort code, full account number or anything from `.env`.

| Tool | Fields |
| --- | --- |
| `get_accounts` | account id, type, description, owner preferred names, currency, opened date, closed flag, timezone (no sort code or account number) |
| `get_balance` | per account: id, type, balance, total balance including pots, spent today |
| `get_pots` | pot id, account id, name, balance, goal, percent of goal, type, deleted flag, total |
| List and search tools (`get_transactions`, `search_transactions`, `largest_transactions`) | per transaction: id, local date and time, amount, direction, display name (merchant, counterparty or description), category, status (settled/pending/declined), foreign amount if different currency, internal-transfer flag, **notes** if any; plus period, totals and counts |
| `get_transaction` | everything above plus account id, full timestamp, settlement time, raw description, merchant (id, name, category, address, online flag, website, emoji), counterparty name, decline reason, top-up flag, pot id, payment scheme, category splits and tags (Monzo's raw `metadata` map is not sent) |
| `spending_by_merchant`, `spending_by_category` | group name, spent, refunded, net, count, first and last date, up to 3 example transaction ids, totals |
| `monthly_cashflow` | per month: money in, out, net, counts, pot moves, top 5 categories |
| `recurring_payments` | name, category, cadence, typical amount, monthly estimate, payments seen, first and last date, next expected, active flag, confidence, last transaction id |
| Every result with history | `data_coverage`: earliest stored date, number of stored transactions, last sync time; a `warning` if Monzo could not be refreshed |

## Secrets handling

- All secrets come from the environment (`.env`, mode 600, never committed; `.gitignore` and CI's secret check guard
  this).
- `grokzo gen-secrets` produces random values with Python's `secrets` module.
- Rotation procedures are in [DEPLOYMENT.md](DEPLOYMENT.md#rotating-secrets).
