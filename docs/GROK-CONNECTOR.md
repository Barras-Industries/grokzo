# Connecting Grok to Grokzo

Grokzo is a remote MCP server. Grok reaches it at:

```
https://<your-host>/mcp
```

Transport: Streamable HTTP (stateless, JSON responses). The server must be reachable over public HTTPS; Grok rejects
`localhost` and private addresses.

> **Verification status (2026-10-06).** Grokzo's OAuth and MCP endpoints are tested in-process and with the official
> MCP Python client. They have **not yet been tested against real Grok**. xAI's documentation only says "complete any
> required authentication"; the OAuth details below (dynamic registration, callback URLs, the manual Client ID form)
> come from third-party integration reports. Fill in the [acceptance checklist](#acceptance-checklist) on the first
> real connection, and update this page with what Grok actually did.

There are three ways in:

| Client | How it authenticates | Section |
| --- | --- | --- |
| grok.com (web, iOS, Android) custom connector | OAuth 2.1: discovery, dynamic client registration, PKCE, owner consent | [1](#1-grokcom-custom-connector) |
| Grok Bot (xAI's agent platform, run by Cursor) | OAuth as above, or a static `Authorization: Bearer` header | [2](#2-grok-bot) |
| xAI API remote MCP tool | Static token in the `authorization` field | [3](#3-xai-api-remote-mcp-for-testing) |

## Before you start

- Grokzo is deployed and `https://<your-host>/healthz` returns `{"status":"ok"}`.
- `GROKZO_PUBLIC_URL` is exactly `https://<your-host>` (no trailing slash). OAuth metadata and token audience are
  built from it.
- Monzo is connected (`https://<your-host>/monzo/connect` shows connected), or `GROKZO_DEMO=1` for a dry run.
- You can sign in as the owner (passphrase, or single sign-on if configured).

## 1. grok.com custom connector

From xAI's connector docs (https://docs.x.ai/grok/connectors):

1. Go to **grok.com/connectors** (on mobile: **Settings → Connectors**).
2. Click **New Connector**, then **Custom**.
3. Name: `Grokzo`. MCP server URL: `https://<your-host>/mcp`.
4. If the form asks for a transport, choose **Streamable HTTP**.
5. Authentication: choose **OAuth** and leave discovered endpoints as they are. Grok should then:
   - call `/mcp`, get `401` with `WWW-Authenticate: Bearer resource_metadata=".../.well-known/oauth-protected-resource/mcp"`;
   - read the protected-resource metadata (also served at `/.well-known/oauth-protected-resource`) and
     `/.well-known/oauth-authorization-server`;
   - register itself at `/register` (dynamic client registration, `token_endpoint_auth_method: none`);
   - open `/authorize` in your browser with PKCE (`S256`).
6. **What you see.** Your browser lands on Grokzo:
   - a sign-in page (passphrase), or a redirect to your identity provider if single sign-on is configured;
   - then the **Approve read access** page, which names the requesting client, shows its registered return address,
     lists what the connection allows and does not allow, and says that tool results are sent to Grok. Press
     **Allow read access** only if you started this connection in Grok.
7. Grok exchanges the code at `/token` and lists the tools. Ask "What's my Monzo balance?" to check.

### If the form asks for a Client ID instead

Some connector forms take pre-registered client details. Grokzo has a built-in public client for this:

| Field | Value |
| --- | --- |
| Client ID | `grok` |
| Client secret | leave blank |
| Authorization endpoint | `https://<your-host>/authorize` |
| Token endpoint | `https://<your-host>/token` |
| Scopes | `monzo:read` |
| Token auth method | `none` (PKCE only) |

### Allowed redirect URIs

Grokzo only sends authorisation codes to these, matched exactly (see `src/grokzo/config.py`):

```
https://grok.com/connectors-oauth-exchange-code/
https://grok.com/connectors/oauth/callback
https://cursor.com/agents/mcp/oauth/callback
```

Both grok.com callbacks have been reported by different third parties; which one Grok uses for which flow is
unverified. If Grok reports `redirect_uri not allowed`, check Grokzo's log for the registration attempt, add the exact
URI to `GROKZO_EXTRA_REDIRECT_URIS`, restart, and update `GROK_REDIRECT_URIS` in the code with what you saw.

## 2. Grok Bot

Grok Bot is xAI's agent platform (https://x.ai/news/introducing-grok-bot); it runs on Cursor's backend and you add MCP
servers by asking the bot. Cursor staff describe it as needing "a public HTTPS URL, using streamable HTTP or SSE".

**Option A, OAuth (recommended):** tell the bot:

> Add this MCP server: https://&lt;your-host&gt;/mcp

The bot shows an approval card, then a connect card; click **Authorize** and you go through the same sign-in and
Approve pages as above. The callback is `https://cursor.com/agents/mcp/oauth/callback`, which is allowlisted.

**Option B, static header:** generate a token (`grokzo gen-secrets` prints one), add it to `GROKZO_STATIC_TOKENS`,
restart, then tell the bot:

> Add this MCP server: name Grokzo, URL https://&lt;your-host&gt;/mcp, header `Authorization: Bearer <token>`

Grok Bot's secret prompt masks the value and keeps it out of the transcript. Reported quirk: a server authenticated
by header shows **Needs auth** on the plugin badge even when it works, because the badge only counts OAuth sign-ins.

## 3. xAI API remote MCP (for testing)

Useful for checking the deployment from a script before involving the Grok app. From
https://docs.x.ai/developers/tools/remote-mcp:

```bash
curl -s https://api.x.ai/v1/responses \
  -H "Authorization: Bearer $XAI_API_KEY" -H 'Content-Type: application/json' \
  -d '{
    "model": "grok-4.7",
    "input": "What did I spend money on yesterday? Use the grokzo tools.",
    "tools": [{
      "type": "mcp",
      "server_url": "https://<your-host>/mcp",
      "server_label": "grokzo",
      "authorization": "<static token>"
    }]
  }'
```

`authorization` is "a token that will be set in the Authorization header". Whether xAI adds `Bearer ` itself is
unverified, so Grokzo accepts both `Authorization: Bearer <token>` and a bare `Authorization: <token>` on `/mcp`
(the token is verified the same way either way).

Use the model name current in xAI's docs; `grok-4.7` is the one their example used on 2026-10-06.

## Troubleshooting

| Symptom | Likely cause and fix |
| --- | --- |
| Grok says it cannot reach the server | `curl https://<host>/healthz` from outside your network; DNS, TLS, firewall, tunnel |
| 401 loop, connector never asks you to sign in | Grok is not doing OAuth discovery: check `curl -i https://<host>/mcp` shows `WWW-Authenticate` with `resource_metadata`; check `GROKZO_PUBLIC_URL` matches the host exactly |
| `redirect_uri not allowed` / `invalid_redirect_uri` | Grok used a callback not in the list; add it to `GROKZO_EXTRA_REDIRECT_URIS` |
| "Request expired" on the consent page | The authorisation request is kept in memory for 10 minutes and is lost on restart; start again from Grok |
| 421 or 403 from `/mcp` | Host header does not match `GROKZO_PUBLIC_URL` (DNS-rebinding protection) |
| Tools fail with "Monzo has not granted access" | Approve (or re-approve) Grokzo in the Monzo app; see [MONZO-SETUP.md](MONZO-SETUP.md) |
| 429 | Rate limit (`GROKZO_RATE_LIMIT_PER_MINUTE`, per client IP; auth endpoints get a quarter of it) |

Logs: `docker compose logs -f grokzo`. They show method, path, status and timing, and `tool=<name> ms=<n>` for each
tool call. They never show query strings, amounts or tokens, so you can share them when asking for help.

## Revoking and rotating

- **Disconnect every OAuth client** (Grok must reconnect): `docker compose exec grokzo grokzo revoke-all`.
- **Rotate a static token**: add the new token to `GROKZO_STATIC_TOKENS` (comma-separated), restart, switch the
  client, remove the old one, restart.
- **Change the owner passphrase**: edit `GROKZO_OWNER_PASSWORD` and restart. Existing Grok connections keep working
  until revoked; run `revoke-all` if the old passphrase may be known.
- Access tokens last `GROKZO_ACCESS_TOKEN_TTL` seconds (default 1 hour); refresh tokens `GROKZO_REFRESH_TOKEN_TTL`
  (default 30 days) and rotate on every use.

## Acceptance checklist

The real acceptance test is Grok answering from real data, not MCP Inspector. Record the date and result of each.

| # | Check | Result |
| --- | --- | --- |
| 1 | `https://<host>/healthz` returns ok from outside the network | |
| 2 | grok.com: New Connector → Custom with the `/mcp` URL is accepted | |
| 3 | Grok performs discovery and registration (log shows `POST /register 201`) | |
| 4 | Which redirect URI Grok registered (copy from the consent page "Return address" and the log) | |
| 5 | Sign-in page, then the Approve read access page, appear; Allow read access returns to Grok | |
| 6 | Grok lists 11 Grokzo tools | |
| 7 | "What's my Monzo balance?" matches the Monzo app | |
| 8 | "What did I spend yesterday?" calls `get_transactions` with `period=yesterday` and matches the app | |
| 9 | "How much have I spent at Amazon this month?" calls `search_transactions` and the total matches | |
| 10 | "Which payments look like recurring subscriptions?" gives a sensible list, described as an estimate | |
| 11 | After an hour, Grok still works (refresh token flow) | |
| 12 | Deny on the consent page leaves Grok without access | |
| 13 | Grok Bot connects (OAuth or header) and answers one question | |
| 14 | xAI API snippet answers one question; note whether `Bearer ` was needed | |
