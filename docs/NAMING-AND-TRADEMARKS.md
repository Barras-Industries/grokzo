# Naming and trademarks

**Summary: "Grokzo" is fine for a private prototype and risky for anything public or commercial. Decide on a name
before buying `grokzo.com` or launching.** This is not legal advice.

## xAI

xAI's published brand guidelines (https://x.ai/legal/brand-guidelines, read 2026-10-06; the company now trades as
SpaceXAI) list under "Don't":

> "Use our Marks in any app title, domain name, or the name of any product or service not made or provided by us."

> "Use our Marks in or as part of your marks."

> "Add anything in close proximity to our Marks in a way that creates an impression of a new mark."

"Grokzo" is "Grok" plus "zo". It uses the mark as part of a product name and of a domain name, which the guidelines
ask third parties not to do. Secondary sources say xAI's US GROK word-mark applications are not yet registered and that
earlier GROK registrations exist; that does not change xAI's stated policy, and a takedown or domain dispute is the
practical risk. Questions go to legal@x.ai.

## Monzo

No public third-party brand or trademark guideline from Monzo was found (unverified). The "-zo" ending echoes Monzo,
which strengthens the impression of an official Monzo–Grok product. Monzo's distinctive coral colour and logo are not
used anywhere in Grokzo, and should not be.

## What the project does now

- Uses the name Grokzo only for the prototype.
- States on every page and in the README: "Grokzo is an independent project and is not affiliated with, endorsed by,
  or sponsored by Monzo Bank Ltd or xAI."
- Uses no Grok or Monzo logos, colours or typefaces.
- Refers to Grok and Monzo descriptively ("connect Monzo to Grok", "works with Grok").

## Recommendation

Rename before a public launch or any commercial use, and keep "for Grok" and "for Monzo" as descriptive phrases only.
Candidate names to check (availability of the domain, the GitHub name, and UK and US trademark searches not yet done):

| Name | Why |
| --- | --- |
| Ledgerline | Neutral, describes a feed of transactions |
| Tally MCP | Plain, descriptive; "Tally" is crowded, so check carefully |
| Pennywise | Friendly; check existing marks, there are several |
| Readonly Bank | States the main property; awkward but clear |
| Moneybridge | Describes the bridge; check existing fintech uses |

The Show HN title can avoid the issue entirely by describing the project rather than naming it (see
[launch/SHOW-HN.md](launch/SHOW-HN.md)).

## If the name changes

Code references are `grokzo` (package, CLI, container, cookie names `grokzo_*`, environment variables `GROKZO_*`).
A rename is a search-and-replace plus new environment variable names; existing deployments would need their `.env`
updated and Grok reconnected if the hostname changes.
