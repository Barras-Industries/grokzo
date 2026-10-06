# Decisions

Short records of significant choices. Newest last. All dated 2026-10-06 unless stated.

## D1. Python and the official MCP SDK (v2)

Python 3.13 with `mcp` 2.3 (the official SDK; `MCPServer`, formerly FastMCP). It ships Streamable HTTP, the OAuth
authorisation-server plumbing (metadata, registration, PKCE, token endpoint) and bearer middleware, so Grokzo only
implements the storage behind them. TypeScript's SDK was the alternative; Python won on the strength of the built-in
auth server and on keeping money and date logic in a language with `Decimal` and `zoneinfo` in the standard library.
Pinned `mcp>=2.3,<3`.

## D2. Streamable HTTP, stateless, JSON responses, at `/mcp`

Grok's custom connectors accept Streamable HTTP (and SSE), and xAI notes Cloudflare quick tunnels break SSE.
Stateless mode means no session affinity and nothing lost on restart; JSON responses are friendlier to proxies. Every
tool call is a single request and response, so streaming buys nothing.

## D3. Grokzo is its own OAuth authorisation server

Grok's custom connectors expect OAuth (discovery, dynamic client registration, PKCE). Options considered:

- Static bearer only: simplest, but third-party reports say grok.com custom connectors need OAuth.
- Delegate to the company identity provider (Keycloak at auth.barrasindustries.com): would need anonymous dynamic
  client registration on the staff realm, which weakens the realm for every other app.
- **Chosen:** a small single-owner authorisation server inside Grokzo. Anyone may register, but registration accepts
  only allowlisted redirect URIs (Grok, Grok Bot), and a code is only issued after the owner signs in and approves.
  Tokens are random and stored hashed; refresh tokens rotate.

## D4. Owner sign-in: passphrase or OIDC

The consent and Monzo pages need to know the owner. Self-hosters get a passphrase (no other dependency). Where an
identity provider exists, OIDC with PKCE, a JWKS-verified ID token, and an email allowlist and/or role check. Barras
uses `auth.barrasindustries.com` (staff realm) once a `grokzo` client exists there; until then, the passphrase.

## D5. Static bearer tokens as a second credential

Grok Bot can send a fixed header and the xAI API's remote MCP tool takes an `authorization` value. Static tokens
(32+ characters, several allowed for rotation, constant-time compare) cover those without weakening OAuth.

## D6. SQLite archive with upsert

Monzo only serves full history for 5 minutes after approval, then 90 days. Grokzo stores every transaction it sees
in SQLite, upserting by id so re-syncs are idempotent and settlements update in place, and never deletes. Queries run
locally, so tool calls are fast and keep working when Monzo is down or needs re-approval. One file, WAL mode, easy to
back up. Raw provider JSON is kept for re-normalisation.

## D7. Money as integer minor units

All amounts are `int` pence internally and in tool output (`minor_units`), with an exact decimal string and a display
string. User-supplied amounts are parsed with `Decimal` and rejected if they have too many decimal places.

## D8. Read-only enforced at the HTTP transport

Not exposing write tools is not enough. The Monzo `httpx` client uses a transport that allows six GET endpoints and
the token exchange and raises for anything else before sending. The provider protocol has no write methods. Tests
fail if either changes. Grokzo also never calls `/oauth2/logout` (outside the allowlist); disconnecting forgets the
token locally.

## D9. Bank-neutral model and provider protocol

The MCP and analytics layers use `grokzo.bank` models and the `ReadOnlyBankProvider` protocol, never Monzo JSON. This
is the one abstraction built ahead of need, because the obvious next step (Open Banking) replaces exactly this
boundary. Nothing else is abstracted.

## D10. Periods in local time

People ask about "yesterday" and "last month" in their own time zone. Tools accept named periods or inclusive dates,
resolved in `Europe/London` (configurable) into UTC half-open intervals, handling BST changes. Every result states the
period and time zone it used.

## D11. Landing page as hand-written static HTML

Barras's house stack for web UIs is SvelteKit with `@barras/ui`. The landing page instead is one static HTML file
with inline CSS using the Barras design-language values (paper and ink, square corners, condensed caps, mono labels)
under Grokzo's own name, with no Barras marks, and no JavaScript. Reasons: this repository is meant to go public and
`@barras/ui` is unlicensed and internal; one page does not need a framework; zero JS gives the best Lighthouse result.
Matthew may overrule this for the Barras-hosted copy. Fonts (Archivo, IBM Plex Mono, OFL) are subset and self-hosted.

## D12. Demo provider

`GROKZO_DEMO=1` serves deterministic, invented, Monzo-shaped data through the real mapper. It powers screenshots and
videos (real finances never appear on screen), lets people try Grokzo without a Monzo client, and drives the tests.

## D13. Temporary hostname

`grokzo.com` is not bought yet and the name carries trademark risk (see
[NAMING-AND-TRADEMARKS.md](NAMING-AND-TRADEMARKS.md)). The Barras instance uses `grokzo.barrasindustries.com` for now.
Redirect URIs for domains we do not own are never allowlisted.

## D14. Token storage

Grokzo's own OAuth tokens and codes are stored as SHA-256 hashes. Monzo tokens must be usable, so they are encrypted
with Fernet using a key derived from `GROKZO_SECRET_KEY`, which lives only in the environment. Monzo refresh tokens
are single use, so the new pair is written before it is used.

## D15. Sync on demand, not on a timer

A tool call triggers a refresh if the last successful sync is older than 5 minutes. No scheduler, no background
polling of the bank when nobody is asking. The only background task is the one-off history import after connecting.
