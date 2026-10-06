# Roadmap

## v1: my Monzo → Grokzo → MCP → Grok (now)

Single user, Monzo Developer API, self-hosted, 11 read-only tools, SQLite history, OAuth for Grok with owner
consent. Remaining before calling v1 done:

- [ ] Deploy to a public host and pass the real-Grok acceptance checklist ([GROK-CONNECTOR.md](GROK-CONNECTOR.md))
- [ ] Connect a real Monzo account and run the manual procedure ([TESTING.md](TESTING.md))
- [ ] Record the demo in demo mode ([DEMO.md](DEMO.md))
- [ ] Decide the name before buying a domain ([NAMING-AND-TRADEMARKS.md](NAMING-AND-TRADEMARKS.md))

## v1.x: polish, still single user

- Scheduled encrypted backups as a compose sidecar.
- A `budget`-style tool: spending against a monthly target per category.
- Better merchant grouping (Monzo `group_id`; known aliases such as AMZN/Amazon).
- Pot history from internal transfers ("how much have I saved this year").
- Owner page showing connected OAuth clients with individual revoke.
- Prometheus-format metrics alongside `/health`.
- Optional webhook from Monzo (`transaction.created`) to sync sooner; needs an allowlist decision, since registering a
  webhook is a write.

## v2: a legitimate multi-user product (not started)

The Monzo Developer API cannot be the basis of a public product: Monzo says it "is not suitable for building public
applications". A public Grokzo would get bank data through regulated Open Banking:

```
User
  |
  v
Grokzo account (sign-up, billing)
  |
  v
Open Banking consent (account information only)
  |
  v
Regulated Open Banking provider (e.g. TrueLayer, Yapily, GoCardless Bank Account Data, Plaid UK)
  |
  v
Monzo / Starling / Barclays / Lloyds / ...
  |
  v
Grokzo financial-data model
  |
  v
Authenticated per-user MCP
  |
  +---- Grok
  +---- Claude
  +---- ChatGPT
  +---- other agents
```

### Regulatory notes (to verify with a professional before any build)

- Accessing UK account data for others is an **account information service** under the Payment Services
  Regulations 2017. Either register with the FCA as an AISP, or operate as an agent of a regulated provider under its
  permissions. Most aggregators offer the agent route.
- **Reconsent:** UK Open Banking access needs periodic reconfirmation (historically 90 days; the FCA's 2022 changes
  moved SCA reauthentication to the provider side and let the AISP reconfirm, with consent duration rules that
  should be checked against current FCA guidance).
- **GDPR:** transaction data reveals special-category information (health, religion, politics through spending).
  Needs a DPIA, a lawful basis, retention limits, deletion on request, and a clear statement that tool results are
  sent to the user's chosen AI provider.
- **Strong customer authentication** happens at the bank; Grokzo never sees bank credentials.
- Read-only stays a hard rule. Payment initiation (PISP) would be a different product and regulatory permission.

### Commercial notes

A hosted service at around £5 a month: multiple banks, persistent history, richer analytics, multiple AI clients,
later cards, investments, liabilities and invoices. Aggregator per-connection costs and the AI client landscape
decide whether that price works.

### What the code already supports

- `ReadOnlyBankProvider` protocol and bank-neutral models (`src/grokzo/bank/`): an aggregator adapter slots in next to
  `MonzoProvider`.
- `transactions.provider` column and raw JSON storage: data from several providers can coexist and be re-normalised.
- MCP tools, analytics and periods never touch Monzo types.
- OAuth with subjects on tokens (`subject="owner"`): the place a per-user subject would go.

### What would have to change

- **Tenancy:** every table keyed by user; queries scoped by the token's subject; no global "owner".
- **Identity:** real user accounts (sign-up, recovery, MFA) instead of a single owner; consent per user.
- **Secrets:** per-user provider tokens in a KMS or envelope encryption, not one key from the environment.
- **Storage:** Postgres instead of SQLite for concurrent users; backups and retention per policy.
- **Audit log:** who (which client, which user) read what, when.
- **Operations:** monitoring, incident response, abuse handling, a published privacy policy and terms.
- **Name:** see [NAMING-AND-TRADEMARKS.md](NAMING-AND-TRADEMARKS.md).
