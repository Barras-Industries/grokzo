# Testing

## Automated

No network access and no real credentials are needed. Monzo is mocked with `respx`; the MCP server runs in process.

```bash
uv sync
uv run pytest -q                                   # 93 passed (2026-10-06)
uv run ruff check src tests && uv run ruff format --check src tests
uv export --no-dev --format requirements-txt --no-emit-project -q > /tmp/req.txt && uv run pip-audit -r /tmp/req.txt --disable-pip
```

CI (`azure-pipelines.yml`) runs the same steps, a check that no secret-looking values are committed, and a container
build. pip-audit reported no known vulnerabilities on 2026-10-06.

| File | Covers |
| --- | --- |
| `tests/test_e2e_mcp.py` | The whole Grok path in process: 401 with resource metadata, authorisation-server metadata, registration rejecting unknown redirect URIs, owner sign-in required (wrong passphrase, open-redirect guard), CSRF on consent, the full flow (register, authorize, sign in, approve, PKCE token exchange), `initialize`, `tools/list` (11 tools, read-only annotations, descriptions), tool calls with structured results, refresh-token rotation and reuse rejection, code replay and wrong verifier, static and bogus tokens, malformed JSON, unknown tool, invalid arguments, path-like ids, health endpoints, security headers, Host header check |
| `tests/test_monzo_client.py` | The read-only guard (every money-moving and write endpoint blocked, other hosts and plain http blocked, reads allowed), no write-looking methods on the provider, authorize URL, code exchange, error bodies not leaked, expired-token refresh and rotation persisted, refresh on 401, invalid refresh token, 403 → re-approval message, not connected, 5xx retries then unavailable, network errors, 429, balances and pots, paging with `since=<tx id>`, history walked in windows under a year, merchant expansion |
| `tests/test_domain.py` | Money formatting and exact sums, float rejection, currency mismatch, amount parsing; parsing Monzo's documented transaction plus pending, declined, pot transfer, foreign currency, unexpanded merchant, nanosecond timestamps, missing fields; periods in London time across BST changes and year ends, inclusive dates, bad input, Monday weeks; search (partial, case-insensitive), amount bounds, declined handling; merchant aggregation with refunds; category splits; cashflow excluding pots; largest; recurring detection (monthly, quarterly, variable amounts, not daily coffee) |
| `tests/test_storage_privacy.py` | Duplicate ingestion is a no-op, settlement updates in place, persistence across reopen, history never deleted by incremental sync, query bounds, Monzo tokens not in plaintext on disk, wrong key detected, configuration validation, and logs free of merchants, amounts, tokens and OAuth codes after real tool calls |

Interop beyond the test client: the built container was run locally in demo mode and driven with the official MCP
Python client (`streamable_http_client` + `ClientSession`) over real HTTP: initialise, list 11 tools, call
`get_balance`, `get_transactions`, `search_transactions`, `recurring_payments`.

**Not covered by automated tests:** real Grok, real Monzo, the OIDC sign-in against a real identity provider, and
TLS. Those are the manual procedure below.

## Manual: real Monzo and real Grok

Do this on the deployed instance. Have the Monzo app open on your phone. Do not screenshot this run; use demo mode for
screenshots.

| # | Step | Expected |
| --- | --- | --- |
| 1 | `curl https://<host>/healthz` | `{"status":"ok"}` |
| 2 | `curl -i https://<host>/mcp` | `401` with `WWW-Authenticate: Bearer ... resource_metadata=...` |
| 3 | Open `https://<host>/monzo/connect` | Sign-in page (or SSO); then the Monzo connection page showing not connected |
| 4 | Press Connect Monzo, log in at Monzo, follow the email link | Grokzo's "Now approve in the Monzo app" page |
| 5 | Approve in the Monzo app within a minute | Within about 10 seconds, logs show `sync ok full=True ... inserted=N` |
| 6 | Reload `/monzo/connect` | `access: approved`, transactions stored, history from your account opening date (or close), `import status: done` |
| 7 | `docker compose exec grokzo grokzo status` | `status: ok`, Monzo healthy, refresh token yes |
| 8 | Add Grokzo in Grok ([GROK-CONNECTOR.md](GROK-CONNECTOR.md)) and approve | Grok lists the tools |
| 9 | Ask "What's my Monzo balance?" | Matches the Monzo app's main balance |
| 10 | Ask "What did I spend yesterday?" | The same transactions as yesterday in the app; total matches |
| 11 | Ask "How much have I spent at Amazon this month?" | Matches searching "Amazon" in the app for this month |
| 12 | Ask "Find my last payment to <a merchant you know>" | Correct date and amount |
| 13 | Ask "How much money is in my pots?" | Matches the app's pots |
| 14 | Ask "Compare spending this month with last month" | Two months, money in and out; this month marked partial |
| 15 | Ask "Which payments look like recurring subscriptions?" | A plausible list; Grok notes it is an estimate |
| 16 | Wait over an hour, ask again | Still works (Grok refreshed its token) |
| 17 | `docker compose logs grokzo` | Paths, statuses and tool names only; no amounts, merchants or tokens |
| 18 | `grokzo revoke-all`, ask again | Grok loses access and must reconnect |

Record results and dates in the acceptance checklist in [GROK-CONNECTOR.md](GROK-CONNECTOR.md).
