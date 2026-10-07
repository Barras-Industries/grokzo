# Monzo Developer API: what we verified (2026-10-06)

Source of truth is the single page https://docs.monzo.com/ (repo `github.com/monzo/docs`), read on 2026-10-06,
plus the Monzo developer forum (https://community.monzo.com/c/uk/developers/43). Anything marked
**unverified** is parsed leniently in code and must not be relied on.

## Terms

> "The Monzo Developer API is not suitable for building public applications. You may only connect to your own
> account or those of a small set of users you explicitly allow."

Regulated AISPs are pointed at Monzo's Open Banking APIs instead. Grokzo v1 is therefore single-user.

## OAuth

- Authorise: `https://auth.monzo.com/?client_id=…&redirect_uri=…&response_type=code&state=…`. The `state`
  must be checked on return.
- Token: `POST https://api.monzo.com/oauth2/token` (form). `grant_type=authorization_code` with `client_id`,
  `client_secret`, `redirect_uri`, `code`. The response includes `expires_in` (21600 in the example: 6 hours),
  `refresh_token`, `user_id`.
- Only **confidential** clients get refresh tokens. Refresh uses the same endpoint with
  `grant_type=refresh_token`. "Refreshing is a one-time operation": the old refresh token dies, so the new
  one must be persisted atomically before anything else.
- "Your client may only have one active access token at a time, per user." Running two Grokzo instances
  against the same client will make them log each other out.
- Strong customer authentication: the token has no permissions until the user approves access in the Monzo
  app. Before approval, a forum report says the token's scope is `third_party_developer_app.pre_verification`.
- `GET /ping/whoami` → `{authenticated, client_id, user_id}`.

## History window

> "After a user has authenticated, your client can fetch all of their transactions, and after 5 minutes, it
> can only sync the last 90 days of transactions. If you need the user's entire transaction history, you
> should consider fetching and storing it right after authentication."

Monzo staff (2019): the 5 minutes start "from when the user approves access to their data in the Monzo app".
Grokzo starts a full backfill as soon as the token works, and keeps everything it has ever seen in SQLite.

**Unverified:** whether a token refresh reopens the window (assume not), and exactly what happens at the
90-day re-consent point. Users report `forbidden.insufficient_permissions` or `forbidden.verification_required`
appearing with no warning. Grokzo reports this as "Monzo needs re-approval" in `/health` and in tool errors.

## Read endpoints used

| Endpoint | Notes |
| --- | --- |
| `GET /accounts` | `account_type` optional (`uk_retail`, `uk_retail_joint`) |
| `GET /balance?account_id=` | `balance`, `total_balance` (incl. pots), `currency`, `spend_today` |
| `GET /pots?current_account_id=` | filter `deleted` ourselves |
| `GET /transactions?account_id=&since=&before=&limit=&expand[]=merchant` | `limit` max 100; `since` is RFC 3339 or a tx id; requests spanning more than about a year return 400 (2024-01 change), so walk history in windows |
| `GET /transactions/{id}?expand[]=merchant` | |

Transaction fields documented: `amount` (minor units, negative = debit), `currency`, `created`, `settled` (empty
string = pending), `category`, `description`, `merchant` (object when expanded), `metadata`, `notes`, `is_load`,
`decline_reason`. **Undocumented but present in practice:** `local_amount`, `local_currency`, `categories`,
`counterparty`, `include_in_spending`, `scheme`. How pot transfers appear is undocumented. We treat
`metadata.pot_id`, `scheme == "uk_retail_pot"` and descriptions starting `pot_` as internal transfers.

## Endpoints Grokzo must never call

| Method | Path | Effect |
| --- | --- | --- |
| PUT | `/pots/{id}/deposit` | moves money |
| PUT | `/pots/{id}/withdraw` | moves money |
| PATCH | `/transactions/{id}` | edits metadata/notes |
| POST | `/feed` | writes to your feed |
| POST | `/attachment/upload`, `/attachment/register`, `/attachment/deregister` | attachments |
| PUT/DELETE | `/transaction-receipts` | receipts |
| POST/DELETE | `/webhooks` | webhooks |
| POST | `/oauth2/logout` | revokes token |

Grokzo does not merely avoid these. Its HTTP transport to Monzo has an allowlist of the five GET endpoints above
plus `POST /oauth2/token`, and raises before any other request leaves the process (see
`src/grokzo/monzo/guard.py`).

## Limits and errors

- No published rate limits. Staff: "at least one request per second" on `/transactions`; back off on 429.
- Error bodies carry a `code` such as `bad_request.invalid_token`, `unauthorized.bad_access_token`,
  `forbidden.insufficient_permissions`, `forbidden.verification_required`. Branch on the prefix.

## Reliability

Forum reports through September 2026 describe client creation failing, auth pages hanging and new clients stuck
on "Client not enabled". The API itself is live and has no deprecation notice. Budget time for the Monzo portal.
