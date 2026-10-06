# Architecture

```
                        ┌──────────────────────────── Grokzo process ─────────────────────────────┐
 Grok ── HTTPS ──▶ proxy│ EdgeMiddleware: rate limit, security headers, path-only access log      │
 (MCP client)           │   ├─ /mcp ............ MCP Streamable HTTP (bearer token required)      │
                        │   │     └─ grokzo.mcp.tools: 11 read-only tools                          │
                        │   │           └─ transactions.analytics / periods (pure functions)      │
                        │   ├─ /.well-known/*, /register, /authorize, /token, /revoke  (MCP SDK)   │
                        │   │     └─ grokzo.auth.oauth.OwnerOAuthProvider (SQLite-backed)          │
                        │   ├─ /owner/*, /oauth/consent ... owner sign-in and Approve page         │
                        │   │     └─ grokzo.auth.owner.OwnerAuth (passphrase or OIDC)              │
                        │   ├─ /monzo/connect, /monzo/callback ... connect Monzo, start backfill  │
                        │   └─ /, /assets/*, /healthz, /health                                     │
                        │                                                                          │
                        │ SyncService ──▶ ReadOnlyBankProvider ──▶ MonzoProvider ──▶ ReadOnlyTransport ──▶ api.monzo.com
                        │      │              (protocol)            (or DemoProvider)   (allowlist)          │
                        │      ▼                                                                   │
                        │ storage.Database (SQLite, WAL) + SecretStore (Fernet)                    │
                        └──────────────────────────────────────────────────────────────────────────┘
```

## Layers

| Path | Responsibility |
| --- | --- |
| `src/grokzo/money.py` | `Money`: integer minor units plus ISO currency; exact formatting; parsing user amounts without floats |
| `src/grokzo/bank/models.py` | Bank-neutral `Account`, `Balance`, `Pot`, `Merchant`, `Transaction`; definitions of spending and income |
| `src/grokzo/bank/provider.py` | `ReadOnlyBankProvider` protocol and error types. No write methods exist |
| `src/grokzo/bank/codec.py` | Transaction ⇄ JSON record for storage |
| `src/grokzo/monzo/guard.py` | `ReadOnlyTransport`: the HTTP allowlist for `api.monzo.com` |
| `src/grokzo/monzo/client.py` | `MonzoProvider`: OAuth, token refresh and rotation, retries, paging, history windows |
| `src/grokzo/monzo/mapper.py` | Monzo JSON → bank models, lenient on undocumented fields |
| `src/grokzo/demo.py` | `DemoProvider`: deterministic invented Monzo-shaped data through the real mapper |
| `src/grokzo/storage/db.py` | SQLite schema, transaction upsert, sync metadata, OAuth tables |
| `src/grokzo/storage/secrets.py` | Encrypted secret storage (Monzo tokens) |
| `src/grokzo/sync.py` | Full backfill and incremental refresh into SQLite |
| `src/grokzo/transactions/periods.py` | Named periods and date ranges in local time → UTC half-open intervals |
| `src/grokzo/transactions/analytics.py` | Search, merchant and category aggregation, cashflow, largest, recurring detection, output shapes |
| `src/grokzo/mcp/tools.py` | MCP server, instructions and tool definitions |
| `src/grokzo/auth/oauth.py` | Single-owner OAuth authorisation server for MCP clients |
| `src/grokzo/auth/owner.py` | Owner session cookie, passphrase throttle, OIDC sign-in |
| `src/grokzo/server/app.py` | Assembles the ASGI app, routes, middleware, health and backfill |
| `src/grokzo/server/pages.py`, `static/` | Server-rendered owner pages and the landing page |
| `src/grokzo/cli.py` | `grokzo serve | gen-secrets | sync | status | revoke-all | monzo-disconnect` |

## Data flow for a question

1. Grok calls a tool on `/mcp` with a bearer token. The MCP SDK's bearer middleware asks
   `OwnerOAuthProvider.load_access_token`, which accepts a static token (constant-time compare) or the SHA-256 of a
   stored, unexpired OAuth access token.
2. The tool resolves the period in local time, then calls `SyncService.ensure_fresh()`: if the last successful sync
   is older than `GROKZO_SYNC_MAX_AGE` (5 minutes), it re-reads the last 14 days from Monzo (capped at 89 days back)
   and upserts.
3. If Monzo is unavailable or needs re-approval but SQLite has data, the tool answers from SQLite and adds a
   `warning`. Balances and pots are always live; transactions always come from SQLite.
4. Analytics run in Python over the matching rows and return structured JSON. The SDK sends it as
   `structuredContent` and as JSON text.

## Sync model

- **Backfill** (after connecting Monzo, or `grokzo sync --full`): for each account (including closed), walk from the
  account's creation date to now in windows of 300 days (Monzo rejects windows over about a year), 100 transactions
  per page, paging with `since=<last tx id>`, merchants expanded.
- **Refresh**: from 14 days before the newest stored transaction, so pending transactions that settle, category
  changes and notes are picked up.
- **Upsert by id**: duplicates are impossible; changed records are updated; nothing is ever deleted.
- The raw Monzo JSON is stored next to the normalised record, so a future mapper change can re-normalise history.

## Replacing Monzo

Anything implementing `ReadOnlyBankProvider` plus `transactions_raw()` can replace `MonzoProvider`: an Open Banking
aggregator adapter would map its payloads to the same models. The `transactions.provider` column records where each
row came from. Nothing in `mcp/`, `transactions/` or `storage/` imports from `monzo/`.
