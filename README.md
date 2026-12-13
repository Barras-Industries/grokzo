# Grokzo

Give Grok read-only access to your Monzo account over MCP.

I wanted to ask Grok questions about my actual finances.

Grok supports custom MCP connectors. Monzo has an API. But there wasn't a straightforward bridge between them.

So I built one.

Grokzo is a small, read-only MCP server that sits between your Monzo account and Grok. It lets you ask things like:

- "What did I spend money on yesterday?"
- "How much have I spent at Amazon this month?"
- "Find the last time I paid JLCPCB."
- "Which payments look like recurring subscriptions?"
- "Compare spending this month with last month."
- "Show me transactions over £100."
- "How much money is in my pots?"

Grok answers by calling Grokzo's tools and reading the structured results.

The project started because I wanted it for myself. It is a single-user prototype built on the Monzo Developer API,
which Monzo only allows for your own account (or a few people you explicitly allow). It is not a hosted service.

Built by Matthew Barras. MIT licensed.

**Live demo:** [grokzo.barrasindustries.com](https://grokzo.barrasindustries.com) (invented data only). Setup guide:
[grokzo.barrasindustries.com/docs](https://grokzo.barrasindustries.com/docs).

<!-- Demo: docs/assets/demo.gif, recorded in demo mode (invented data). Not recorded yet; see docs/DEMO.md. -->
> **Demo:** a GIF of Grok answering "What did I spend yesterday?" will go here (`docs/assets/demo.gif`). It is
> recorded in demo mode with invented data. See [docs/DEMO.md](docs/DEMO.md).

## Screenshots

Landing page and the owner's consent page (demo mode, no real data):

| Landing page | Consent page (what you see when Grok connects) |
| --- | --- |
| ![Landing page](docs/assets/landing-desktop.png) | ![Consent page](docs/assets/page-consent.png) |

More in [docs/assets/](docs/assets/): `landing-phone.png`, `landing-dark.png`, `page-login.png`, `page-monzo.png`.

## Status

| What | State |
| --- | --- |
| Monzo adapter, sync, SQLite history, analytics | Done, tested against a mocked Monzo API |
| MCP server (11 read-only tools, Streamable HTTP) | Done, tested in-process and with the official MCP Python client |
| OAuth for Grok (discovery, dynamic registration, PKCE, owner consent) | Done, tested in-process |
| **Real Grok connecting to a deployed Grokzo** | **Not yet verified.** Grok's OAuth behaviour is documented here from third-party reports; the acceptance checklist is in [docs/GROK-CONNECTOR.md](docs/GROK-CONNECTOR.md) |
| Real Monzo account | Not yet verified; procedure in [docs/TESTING.md](docs/TESTING.md) |

## How it works

```
  Monzo Developer API          Grokzo (your server)                        Grok
 ┌──────────────────┐   read  ┌───────────────────────────────┐   MCP   ┌──────────────┐
 │ accounts         │ ──────▶ │ read-only Monzo client        │ ◀────── │ custom       │
 │ balance, pots    │  only   │ SQLite: every transaction     │  tools  │ connector    │
 │ transactions     │         │   it has ever seen            │ ──────▶ │ (OAuth)      │
 └──────────────────┘         │ analytics: search, totals,    │ results └──────────────┘
                              │   cashflow, recurring         │
                              │ OAuth server: only you can    │
                              │   approve a connection        │
                              └───────────────────────────────┘
```

- **Monzo → Grokzo.** Grokzo uses a confidential Monzo OAuth client. After you approve it in the Monzo app it imports
  your full history (Monzo allows that only in the first 5 minutes) and then keeps a trailing window in sync. Every
  transaction it sees is stored in SQLite and kept, so history survives Monzo's 90-day limit.
- **Grokzo → Grok.** Grokzo is a remote MCP server at `https://<your-host>/mcp` (Streamable HTTP). Grok connects as a
  custom connector using OAuth (dynamic client registration and PKCE). The authorisation step is a page on your
  Grokzo that only you can pass: you sign in, then press **Allow read access**.
- **Bank-neutral core.** The MCP tools never see Monzo JSON. They work on a small bank-neutral model, so the Monzo
  adapter could later be swapped for an Open Banking provider without touching the MCP layer.

More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Tools

All tools are annotated `readOnlyHint: true`, `destructiveHint: false`. Amounts are always
`{minor_units, value, currency, display}`, with exact integer pence and negative values for money out.

| Tool | Answers |
| --- | --- |
| `get_accounts` | Which accounts exist (personal, joint), ids, owners, currency |
| `get_balance` | Current balance, balance including pots, Monzo's "spent today" (live) |
| `get_pots` | Pots with balances, goals and progress (live) |
| `get_transactions` | Transactions in a period, newest first, plus totals for the whole period |
| `get_transaction` | Full detail of one transaction: merchant, address, notes, splits, foreign amount |
| `search_transactions` | Find by merchant/text, amount range, direction, category |
| `spending_by_merchant` | Spend per merchant, with refunds netted, biggest first |
| `spending_by_category` | Spend per Monzo category, splits counted per split |
| `monthly_cashflow` | Money in, out and net per month, top categories; `months=2` to compare |
| `largest_transactions` | Biggest payments out (or in) in a period |
| `recurring_payments` | Best-effort subscriptions and bills detected from history, with monthly cost |

Periods are calendar dates in `Europe/London` (configurable): `today`, `yesterday`, `this_week`, `last_week`,
`this_month`, `last_month`, `last_7_days`, `last_30_days`, `last_90_days`, `this_year`, `last_year`, `all_time`, or
`from_date`/`to_date`.

## Security model, briefly

- **Read-only by construction.** The HTTP transport used for Monzo allows six GET endpoints plus the OAuth token
  exchange, and refuses everything else (pot deposits and withdrawals, transaction edits, feed items, webhooks,
  attachments) before a request leaves the process. Tests enforce this.
- **Only you can connect a client.** Anyone may register an OAuth client, but an authorisation code is only issued
  after the owner signs in (passphrase, or single sign-on with your own OIDC provider) and allows read access. Redirect
  URIs are restricted to Grok's and Grok Bot's.
- **Secrets stay out of the repo and the logs.** Configuration is environment variables. Monzo tokens are encrypted
  in the database with a key that lives only in the environment (they have to be decryptable, because Monzo needs
  them on every request). Credentials Grokzo only checks (its own OAuth tokens and codes) are stored as SHA-256
  hashes. Logs
  record method, path, status and tool name, never query strings, amounts, merchants or tokens.
- **What Grok sees.** Tool results go to Grok (and so to xAI). That is the point, but it means your transactions
  leave your server when you ask about them. The exact fields are listed in
  [docs/SECURITY.md](docs/SECURITY.md#what-grok-receives).

Threat model and disclosure policy: [SECURITY.md](SECURITY.md), [docs/SECURITY.md](docs/SECURITY.md).

## Try it with dummy data (no Monzo needed)

Needs only Docker. No bank, no domain, no accounts:

```bash
git clone <repository-url> grokzo && cd grokzo
scripts/try-demo.sh
```

It starts Grokzo with invented transactions behind a temporary public HTTPS address (a Cloudflare quick tunnel) and
prints the address and a token. Give both to Grok (Grok Bot: "Add this MCP server: <address>/mcp", then the token;
grok.com: Connectors > New Connector > Custom) and ask "What did I spend yesterday?". `scripts/try-demo.sh --local`
runs it on `http://localhost:8000` only, for curl or MCP Inspector (Grok cannot reach localhost).
`scripts/try-demo.sh --stop` removes it.

Without Docker, with [uv](https://docs.astral.sh/uv/):

```bash
uv sync
uv run grokzo gen-secrets > .env
printf 'GROKZO_PUBLIC_URL=http://localhost:8000\nGROKZO_DEMO=1\n' >> .env
set -a; . ./.env; set +a
uv run grokzo serve
```

## Can I host it at home?

Yes. Grok runs in the cloud and cannot reach `localhost` or private addresses, so a home machine needs a public
HTTPS address. The simplest is a Cloudflare Tunnel (free with a domain on Cloudflare, no port forwarding): `deploy/compose.tunnel.yml`. Any
machine that runs Docker will do. See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Install: fresh Debian 13 server → running Grokzo

You need a small VPS (1 vCPU, 1 GB RAM is plenty), a domain name, and a Monzo account. These commands assume you are
root (or prefix with `sudo`) and that `mcp.example.com` is your hostname.

1. Point DNS at the server: an `A` record (and `AAAA` if you have IPv6) for `mcp.example.com`.

2. Install Docker from Docker's own repository:

   ```bash
   apt-get update && apt-get install -y ca-certificates curl git
   install -m 0755 -d /etc/apt/keyrings
   curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
   echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] \
     https://download.docker.com/linux/debian $(. /etc/os-release && echo $VERSION_CODENAME) stable" \
     > /etc/apt/sources.list.d/docker.list
   apt-get update && apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
   ```

3. Open only SSH, HTTP and HTTPS (optional but recommended):

   ```bash
   apt-get install -y ufw && ufw allow OpenSSH && ufw allow 80/tcp && ufw allow 443/tcp && ufw --force enable
   ```

4. Get Grokzo and configure it:

   ```bash
   git clone <repository-url> /opt/grokzo && cd /opt/grokzo
   cp .env.example .env && chmod 600 .env
   docker build -t grokzo:local .
   docker run --rm grokzo:local grokzo gen-secrets   # paste the values into .env
   ```

   In `.env` set at least `GROKZO_PUBLIC_URL=https://mcp.example.com`, `GROKZO_DOMAIN=mcp.example.com`,
   `GROKZO_SECRET_KEY`, `GROKZO_OWNER_PASSWORD`, and (after [Monzo setup](docs/MONZO-SETUP.md))
   `MONZO_CLIENT_ID` and `MONZO_CLIENT_SECRET`. Use `GROKZO_STATIC_TOKENS` only if you will use Grok Bot or the
   xAI API.

5. Start it. Caddy obtains the TLS certificate automatically:

   ```bash
   docker compose up -d --build
   curl -s https://mcp.example.com/healthz     # {"status":"ok"}
   ```

6. Connect Monzo: open `https://mcp.example.com/monzo/connect`, sign in with your owner passphrase, press
   **Connect Monzo**, log in at Monzo, then **approve in the Monzo app straight away**. See
   [docs/MONZO-SETUP.md](docs/MONZO-SETUP.md).

7. Connect Grok: add a custom connector with URL `https://mcp.example.com/mcp`. See
   [docs/GROK-CONNECTOR.md](docs/GROK-CONNECTOR.md).

Other deployments (an existing Traefik, a Cloudflare Tunnel from a home server with no open ports), backups and
updates: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Limitations

Being candid about these:

- **Personal use only.** The Monzo Developer API "is not suitable for building public applications". Grokzo is for
  your own account. A public version would need regulated Open Banking access; see [docs/ROADMAP.md](docs/ROADMAP.md).
- **History window.** Monzo returns full history only in the first 5 minutes after you approve access in the app;
  after that, the last 90 days. Grokzo imports everything in that window and keeps what it has seen, but if you miss
  the window it starts with 90 days.
- **Re-approval.** Monzo asks you to re-approve developer access roughly every 90 days. Until you do, Grokzo serves
  the history it already has and says that it could not refresh.
- **One token per client.** Monzo allows one active access token per client and user. Do not run two Grokzo
  instances against the same Monzo client.
- **Recurring payments are a heuristic.** They are inferred from payment history, not read from Monzo's direct debit
  list.
- **Single user.** One owner, one Monzo login. No accounts, teams or billing.
- **Grok's OAuth details are not officially documented.** xAI's docs say "complete any required authentication".
  The callback URLs and registration behaviour Grokzo allows come from third-party reports and have not yet been
  confirmed against real Grok by this project.
- **Pending transactions** can change when they settle; Grokzo re-reads the last 14 days on every sync to pick that up.

## Documentation

- [docs/GROK-CONNECTOR.md](docs/GROK-CONNECTOR.md): connecting Grok, Grok Bot and the xAI API
- [docs/MONZO-SETUP.md](docs/MONZO-SETUP.md): creating the Monzo client and connecting
- [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md): deployment options, backups, updates, rotation
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how the code is organised
- [docs/SECURITY.md](docs/SECURITY.md): threat model and what Grok receives
- [docs/TESTING.md](docs/TESTING.md): automated tests and the manual real-account procedure
- [docs/DECISIONS.md](docs/DECISIONS.md): significant choices and why
- [docs/ROADMAP.md](docs/ROADMAP.md): what next, including the Open Banking path
- [docs/NAMING-AND-TRADEMARKS.md](docs/NAMING-AND-TRADEMARKS.md): the name is a known risk
- [docs/research/monzo-api.md](docs/research/monzo-api.md): what we verified about the Monzo API

## Licence

MIT. See [LICENSE](LICENSE).

---

Grokzo is an independent project and is not affiliated with, endorsed by, or sponsored by Monzo Bank Ltd or xAI.
