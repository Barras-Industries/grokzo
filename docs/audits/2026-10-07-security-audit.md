# Grokzo security audit — 7 October 2026

## Decision

NO-GO for connecting Matthew’s personal Monzo account. The live public service is reachable, but its effective demo/live mode, owner authentication configuration, and host/storage controls are not verifiable from read-only external checks. Do not enter Monzo credentials or approve a bank-data grant until the private host configuration has been checked and the go/no-go items below are closed.

This is a bounded code and external-surface audit, not a host penetration test or independent certification. No Monzo credentials, account data, or authenticated private endpoints were accessed. No production setting was changed.

## Evidence and findings

### High — production mode and owner authentication not externally verified

- `https://grokzo.barrasindustries.com/` is live, HTTPS, and represents itself as the Monzo connector. `/healthz` returns `{"status":"ok"}`; `/mcp` returns 401 without credentials. The OAuth protected-resource metadata is public as expected.
- DNS resolves through Cloudflare. TLS 1.3 and HSTS are present. Response headers include `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, and a restrictive CSP.
- This external evidence does not establish whether `GROKZO_DEMO=1` is set, whether Monzo client credentials are present, or whether owner login is OIDC restricted to Matthew. Public health is unauthenticated and intentionally reveals service health; do not infer configuration from it.
- Code supports demo mode, which substitutes invented data and blocks Monzo connect, but configuration does not force demo mode to have no Monzo credentials. The live operational environment must be verified directly before connecting any account.
- Owner passphrase fallback is supported. A passphrase is a weaker operational gate than an existing, verified OIDC client restricted by owner email/role. OIDC client configuration is not externally observable.

### Medium — financial history and recovery copies are not encrypted by the application

- `SECURITY.md` states transaction data is plaintext in SQLite; only Monzo tokens are Fernet-encrypted. Database plus `.env` exposes reusable Monzo credentials. Backups must be encrypted separately and the key kept separately.
- Deployment docs describe manual SQLite online backup plus encryption, but no automated encrypted backup, retention, restore test, or host disk encryption was verified. Do not assume these controls exist on Vultr.

### Medium — publicly reachable login surface

- The owner page and authentication endpoints are internet-facing. Code has IP rate limits and owner-login throttling; these are in-memory/process-local and reset on restart, and rate limiting relies on the configured proxy header being trustworthy. External tests did not exercise or verify runtime values or proxy-to-container network isolation.
- The public app advertises source not yet published, while the repository is available internally. This limits independent review but is not itself a vulnerability.

### Low — supply-chain/build controls and gaps

- Repository CI defines locked dependency installation, Ruff lint/format, tests, pip-audit, a secret-pattern scan, and container build; no deployment stage is configured. The code repository is at clean `main`, commit `087b0da8cfa0306d349854933e4350e75ac0f029`.
- Local checks: 101 tests passed; Ruff lint and formatting passed; `pip-audit` of declared runtime dependency ranges reported “No known vulnerabilities found”. This is not equivalent to auditing the exact deployed image/lockfile. `docker compose config` could not validate deployment manifests because the required private `.env`/tunnel values are absent; no secret values were created or guessed.
- Secret check: tracked credential patterns found no actual `.env`; `.env` is ignored. Do not treat pattern scans as proof that every secret is absent from git history or deployment logs.

### Controls verified in code, not live runtime

- MCP tools require bearer auth; owner approval gates OAuth; auth code/PKCE and token handling are implemented and tests cover security paths.
- Monzo transport allowlists GET-only financial endpoints (plus OAuth token POST), blocking payment/transfer methods before request. 101 tests pass, including unauthorized MCP, consent CSRF, code replay/PKCE, refresh rotation, owner logout, token encryption, log privacy, and endpoint allowlisting.
- Docker definitions use non-root UID, read-only root filesystem, dropped capabilities, `no-new-privileges`, no published application port, and 512 MB memory cap. Traefik definition expects the shared `webproxy` network and trusted HTTPS ingress. These are repository configuration, not evidence of the live container’s actual settings.

## Required go/no-go checklist

Before any personal Monzo connection, an operator with private host access must verify and record (without copying values into chat/report):

1. The running image digest matches reviewed `main` and its CI checks pass.
2. `GROKZO_DEMO=1`; `MONZO_CLIENT_ID` and `MONZO_CLIENT_SECRET` are absent; demo provider is active and `/monzo/connect` explicitly says demo. Ideally enforce this combination in code/config so demo mode cannot silently coexist with Monzo credentials.
3. Owner auth is the existing Keycloak OIDC client, restricted to Matthew’s approved identity/role; no passphrase fallback, broad role, extra redirect URI, or static bearer token is enabled unless explicitly justified.
4. Vultr container is non-root, read-only, capability-free, no-new-privileges, private behind the intended proxy, and no direct public app port exists; host patching/firewall and disk encryption state are known.
5. Database/backups are encrypted at rest, isolated from the web container, have defined retention and a tested restore; `GROKZO_SECRET_KEY` is stored separately and access-limited. Logs contain no request bodies, OAuth query strings, tokens, or financial data.
6. Matthew reviews the disclosed data path: account/transaction outputs are sent to Grok/xAI; Grokzo is read-only, but a leaked Monzo token has broader Monzo API capability than the app’s allowlist.
7. Only after these checks pass should Matthew perform the Monzo owner login/consent himself. Verify the resulting connection using invented/test data first; never send real transactions to a public demo or capture them in screenshots.

Until all seven are verified, the decision remains NO-GO. No production changes or Monzo access were performed during this audit.

## Status of the checklist (updated as items close)

| # | Item | Status | Evidence / owner |
| --- | --- | --- | --- |
| 1 | Running image matches reviewed main, CI green | Code done: `/health` shows `build_commit`; operator to verify | John: deploy with `GROKZO_BUILD_COMMIT=$(git rev-parse HEAD)`; ADO pipeline still to be created |
| 2 | Demo mode with no Monzo credentials | Verified 12 Dec 2026: production runs `GROKZO_DEMO=1` with every `MONZO_*` and OIDC variable empty, build commit `45858854` (main at that date). Code: startup refuses `GROKZO_DEMO=1` with `MONZO_*` set; `/health` shows `mode` | John (operator check, 12 Dec 2026) |
| 3 | Owner auth = Keycloak OIDC restricted to Matthew; no passphrase/static token unless justified | Open | John: create the `grokzo` staff-realm client and group; in OIDC mode the passphrase form is disabled. Static token: currently used by Grok Bot; remove before live, or Matthew accepts it explicitly (it bypasses the approval screen) |
| 4 | Container hardening and host state on Vultr | Verified 12 Dec 2026: the production container runs as user `grokzo`, with a read-only root filesystem, all capabilities dropped and no published ports (reached only through the reverse proxy). Host patching, firewall and disk encryption not yet recorded | John (operator check, 12 Dec 2026); host state still to record |
| 5 | Encrypted backups, retention, tested restore, separate key | Code done: `scripts/backup.sh` (age, public-key only on server, retention, `--verify`), tested on lab-02 with demo data | John: install timer, keep identity off server, run `--verify` once |
| 6 | Matthew reviews the data path to Grok/xAI and token risk | Open | Matthew |
| 7 | Matthew performs the Monzo connection himself, only after 1 to 6 | Open | Matthew |

Decision after the 12 Dec 2026 checks: still NO-GO for real Monzo data. Items 3, 5, 6 and 7 remain open.
