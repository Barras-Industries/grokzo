# Deployment

Grokzo is one container with one SQLite file. Anything that can run Docker and give it a public HTTPS hostname will
do; no Kubernetes, no external database.

Requirements: about 1 vCPU and 512 MB RAM, a hostname, and outbound HTTPS to `api.monzo.com`. Grok must be able to
reach `https://<host>/mcp` from the internet.

## Choose a front end

| Option | Use when | File |
| --- | --- | --- |
| A. Caddy | A fresh VPS with ports 80 and 443 open; Caddy gets certificates automatically | `docker-compose.yml` |
| B. Existing Traefik | You already run Traefik with a Let's Encrypt resolver | `deploy/compose.traefik.yml` |
| C. Cloudflare Tunnel | A home or lab machine with no inbound ports; the domain is on Cloudflare | `deploy/compose.tunnel.yml` |

All three run the same image with the same hardening: read-only root filesystem, `/tmp` as tmpfs, all capabilities
dropped, `no-new-privileges`, 512 MB memory limit, `restart: unless-stopped`, log rotation, and a container health
check against `/healthz`. Each sets `GROKZO_CLIENT_IP_HEADER` for rate limiting: `x-forwarded-for` for Caddy and
Traefik (Grokzo uses the right-most entry, the one the proxy appended) and `cf-connecting-ip` for the tunnel. That is
safe only because the proxy is the only thing that can reach the app (the app publishes no ports of its own). Behind a
Cloudflare-proxied record in front of Traefik, the right-most `X-Forwarded-For` entry is a Cloudflare edge address, so
limits apply per edge rather than per client; acceptable for one user.

### A. Caddy on a Debian VPS

The README has the full fresh-Debian walkthrough. In short:

```bash
git clone <repository-url> /opt/grokzo && cd /opt/grokzo
cp .env.example .env && chmod 600 .env        # fill in; GROKZO_DOMAIN=<host>, GROKZO_PUBLIC_URL=https://<host>
docker compose up -d --build
```

`deploy/Caddyfile` turns off Caddy's admin API and its access log (which would contain OAuth codes in query strings),
and strips any client-sent `CF-Connecting-IP`.

### B. Behind an existing Traefik

```bash
docker compose -f deploy/compose.traefik.yml --env-file .env up -d --build
```

Expects an external Docker network `webproxy`, an entrypoint `websecure` and a certificate resolver `le`; change the
labels if yours differ. Set `GROKZO_HOST_RULE=<host>` in `.env`.

### C. Cloudflare Tunnel (no open ports)

1. In Cloudflare Zero Trust → Networks → Tunnels, create a tunnel, add a public hostname (`<host>`) with service
   `http://grokzo:8000`, and copy the tunnel token.
2. Put it in `.env` as `CLOUDFLARE_TUNNEL_TOKEN=...`.
3. `docker compose -f deploy/compose.tunnel.yml --env-file .env up -d --build`

`cloudflared` sets `CF-Connecting-IP`, which Grokzo uses for rate limiting. Grok rejects private addresses, so the
public hostname must be the Cloudflare one.

## Data and backups

The volume `grokzo-data` is mounted at `/data`; the database is `/data/grokzo.sqlite3` (WAL mode). It holds:

- every transaction Grokzo has seen (the only copy of anything older than Monzo's 90-day window);
- Monzo access and refresh tokens, encrypted with a key derived from `GROKZO_SECRET_KEY`;
- OAuth client registrations, and SHA-256 hashes of Grokzo's own access and refresh tokens.

Use `scripts/backup.sh`. It takes a consistent online copy with SQLite's backup API and encrypts it with
[age](https://age-encryption.org/) to a **public** key, so the server can write backups but cannot read them:

```bash
apt-get install -y age
age-keygen -o grokzo-backup.key          # do this on YOUR machine; keep the key off the server
age-keygen -y grokzo-backup.key > /etc/grokzo-backup.pub   # copy only the public line to the server
scripts/backup.sh grokzo-grokzo-1 /var/backups/grokzo /etc/grokzo-backup.pub 30   # container, dir, recipient, keep days
```

Run it daily (cron or a systemd timer) and copy the `.age` files off the machine. Test a restore regularly, on your
own machine:

```bash
scripts/backup.sh --verify grokzo-<stamp>.sqlite3.age grokzo-backup.key   # prints integrity=ok and the date range
```

Keep `GROKZO_SECRET_KEY` **separately** (a password manager): without it the Monzo tokens in a backup cannot be
decrypted (you would just reconnect Monzo), and with it plus a decrypted backup someone could use your Monzo token.
The transaction history is not encrypted by Grokzo inside the database, which is why the backup is.

Restore: decrypt with `age -d -i grokzo-backup.key`, stop the stack, copy the file into the volume as
`/data/grokzo.sqlite3`, start.

## Health and monitoring

| Endpoint | Auth | Returns |
| --- | --- | --- |
| `GET /healthz` | none | `{"status":"ok"}` or 503 if the database is unreachable. For uptime probes |
| `GET /health` | owner session, `GROKZO_HEALTH_TOKEN`, or a static token, as `Authorization: Bearer` | Monzo connection and token state, last sync and last error, backfill status, stored transaction count and earliest date, OAuth client count, request and tool-call counters |

`/health` contains no amounts, merchants or tokens. From the host: `docker compose exec grokzo grokzo status`.

## Updates

```bash
cd /opt/grokzo && git pull && GROKZO_BUILD_COMMIT=$(git rev-parse HEAD) docker compose up -d --build
```

`GROKZO_BUILD_COMMIT` is baked into the image and shown as `build_commit` in `/health`, together with `mode`
(`demo` or `monzo`) and the owner sign-in method, so you can check what is actually running against `main`.
Grokzo refuses to start if `GROKZO_DEMO=1` is combined with Monzo credentials.

The schema is created on start; there are no migrations yet (`meta.schema_version` = 1). Read the changelog in the
pull request before updating.

## Logs

`docker compose logs -f grokzo`. One line per request (method, path, status, milliseconds) and per tool call (name,
milliseconds), plus sync summaries (counts only). No query strings, request bodies, amounts, merchants or tokens.
Rotated by Docker at 10 MB × 5.

## Rotating secrets

| Secret | How | Effect |
| --- | --- | --- |
| `GROKZO_OWNER_PASSWORD` | edit `.env`, `docker compose up -d` | New sign-ins need the new value; run `grokzo revoke-all` if the old one leaked |
| OAuth grants to Grok | `docker compose exec grokzo grokzo revoke-all` | Grok must reconnect and you approve again |
| `GROKZO_STATIC_TOKENS` | add new, restart, switch the client, remove old, restart | Comma-separated list allows overlap |
| `GROKZO_HEALTH_TOKEN` | edit, restart | Update your monitor |
| `MONZO_CLIENT_SECRET` | rotate at developers.monzo.com, edit, restart | Refresh uses the new secret |
| Monzo tokens | `grokzo monzo-disconnect`, then `/monzo/connect` | New approval in the app |
| `GROKZO_SECRET_KEY` | edit, restart, then reconnect Monzo | Old encrypted Monzo tokens become unreadable; owner sessions end. History is unaffected |
| `GROKZO_OIDC_CLIENT_SECRET` | rotate in your IdP, edit, restart | Next owner sign-in uses it |

## Barras internal deployment (pending)

For Barras Industries' own instance:

- Host: `grokzo.barrasindustries.com` until `grokzo.com` is decided (see
  [NAMING-AND-TRADEMARKS.md](NAMING-AND-TRADEMARKS.md)). Moving host later means updating `GROKZO_PUBLIC_URL`, the
  Monzo redirect URL, and reconnecting Grok.
- Runtime: a small Debian 13 VM on the lab-05 Proxmox host, using option C (Cloudflare Tunnel). Pending SSH or API
  access to lab-05 and approval for the DNS record.
- Owner sign-in: single sign-on through `https://auth.barrasindustries.com/realms/staff`, with
  `GROKZO_OIDC_REQUIRED_ROLE=grokzo:access` and `GROKZO_OIDC_ALLOWED_EMAILS` set to the owner. This needs a Keycloak
  client `grokzo` (confidential, PKCE S256, redirect `https://grokzo.barrasindustries.com/owner/callback`), client role
  `access` and group `/apps/grokzo` in BI-Utilities `identity/config/10-staff.json`. That is a production identity
  change and needs Matthew's approval. Until then the instance uses the owner passphrase.
- Grok never talks to Keycloak; it registers with Grokzo's own OAuth endpoints. Keycloak only authenticates the owner's
  browser on the consent and Monzo pages.
