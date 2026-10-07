# Show HN draft

**Do not post until readers can actually try it.** A landing page alone does not qualify for Show HN. Needed:

- a runnable public repository with the licence in place;
- the synthetic-data demo (`GROKZO_DEMO=1`) working from a fresh clone with no bank credentials;
- the real-Grok acceptance checklist passed ([../GROK-CONNECTOR.md](../GROK-CONNECTOR.md));
- the demo GIF recorded **in demo mode**.

The name is decided (Grokzo). The footer states independence; it does not resolve the naming risk described in
[../NAMING-AND-TRADEMARKS.md](../NAMING-AND-TRADEMARKS.md).

## Title

> Show HN: Grokzo – A self-hosted Monzo MCP server for Grok

## URL

The public repository.

## Post text

I wanted to ask Grok questions about my actual finances: what did I spend yesterday, how much have I spent at Amazon
this month, which payments look like recurring subscriptions.

Grok supports custom MCP connectors and Monzo has a developer API, but nothing joined them up, so I built a small
bridge. You run it yourself (one container, one SQLite file), connect your Monzo account once, add it to Grok as a
custom connector, and ask.

Things I cared about:

- The MCP tools are read-only. The HTTP client it uses for Monzo only allows a list of read endpoints plus the token
  exchange; pot withdrawals, transaction edits and so on are refused before a request leaves the process, and the
  tests fail if anyone widens that. The server still holds your data and Monzo credentials, so it needs looking
  after like anything else holding financial data.
- Only I can connect a client. Grok needs OAuth (dynamic registration and PKCE), so the server is its own small
  authorisation server, and the approval step is a page that needs my passphrase.
- It keeps history. Monzo only gives you full history in the first five minutes after you approve an app, then 90
  days, so it imports everything in that window and stores it.
- Answers are structured: the tools do the adding up (by merchant, by category, by month) rather than leaving it to
  the model, and amounts are integer pence internally. Tool results are sent to Grok to produce the answer.

Limitations, honestly: Monzo's developer API is for personal use only, so this is a single-user tool, not a service.
Monzo asks you to re-approve roughly every 90 days. Subscription detection is a heuristic. And every answer means
sending some of your transactions to Grok, which is the point, but worth saying.

The screenshots and demo use generated data.

Grokzo is an independent project and is not affiliated with, endorsed by, or sponsored by Monzo Bank Ltd or xAI.

## First comment (technical detail)

Some details for anyone curious:

- Python 3.13 and the official MCP SDK (v2). Streamable HTTP, stateless, JSON responses.
- Eleven tools: accounts, balance, pots, list, get one, search, by merchant, by category, monthly cashflow, largest,
  recurring. Each takes named periods ("yesterday", "last_month") or dates, resolved in Europe/London, because that is
  how people ask and models are unreliable at date arithmetic.
- OAuth: discovery (RFC 9728/8414), dynamic registration (RFC 7591) restricted to Grok's callback URLs, PKCE, hashed
  single-use codes, rotating refresh tokens. Owner sign-in is a passphrase or OIDC. There is also a static bearer
  token option for clients that just send a header.
- Monzo: confidential client so refresh tokens exist; refresh tokens are single use, so the new pair is stored before
  use. Monzo rejects listing windows over about a year, so history is walked in 300-day windows.
- Data: SQLite, upsert by transaction id, raw JSON kept. The core model is bank-neutral, so swapping Monzo for an Open
  Banking aggregator would not touch the MCP layer.
- Privacy: logs are method/path/status/tool name only; there is a test that runs tools and greps the logs for
  merchant names and amounts.
- What it does not do: anything multi-user. A public version would need regulated Open Banking access (AISP
  permissions or an agent arrangement), which is a different project.

Happy to answer questions about the Monzo API quirks or Grok's connector behaviour.
