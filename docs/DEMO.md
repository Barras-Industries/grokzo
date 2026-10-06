# Recording the demo

**Rule: never show real financial data on screen.** Every screenshot, GIF and video uses demo mode
(`GROKZO_DEMO=1`), which serves invented, deterministic data and never contacts Monzo. Do not record a session
connected to a real account, even with blurring.

## Existing screenshots (demo mode)

In `docs/assets/`:

| File | Shows |
| --- | --- |
| `landing-desktop.png`, `landing-phone.png`, `landing-dark.png` | The landing page |
| `page-login.png` | Owner sign-in |
| `page-consent.png` | The Approve connection page Grok sends you to |
| `page-monzo.png` | The Monzo connection page in demo mode |

Still to record: `demo.gif` (or a short video) of Grok answering questions.

## Set up a demo instance

The demo must be reachable by Grok, so it needs a public HTTPS host, separate from your real instance:

```bash
# on the demo host, in a separate checkout or compose project
cp .env.example .env
# set GROKZO_PUBLIC_URL / GROKZO_DOMAIN to the demo hostname, secrets from `grokzo gen-secrets`,
# leave MONZO_* empty, and:
GROKZO_DEMO=1
docker compose up -d --build
```

Add it to Grok as a separate connector (for example "Grokzo demo"). Disconnect your real Grokzo connector in Grok
while recording, so Grok cannot call it by accident.

The demo data covers about 14 months: a salary on the 25th, rent on the 1st, Netflix, Spotify, Apple, PureGym,
Octopus Energy, quarterly GitHub, groceries at Tesco and Sainsbury's twice a week, Pret most weekday mornings, TfL,
occasional Amazon, Dishoom and Trainline, JLCPCB orders charged in USD every other month, pot transfers, an Amazon
refund, a declined payment, and a top-up. Yesterday always has Pret, Tesco and Trainline. All names are real
businesses used as fictional examples; the person, amounts and accounts are invented.

## Script

1. Show the landing page briefly.
2. In Grok, show the connector list with Grokzo connected.
3. Ask: **"What did I spend money on yesterday?"** Grok calls `get_transactions` (period `yesterday`) and lists Pret,
   Tesco and Trainline with a total.
4. Ask: **"How much have I spent at Amazon this month?"** (`search_transactions`)
5. Ask: **"Find my last payment to JLCPCB."** (`search_transactions`; note the USD amount)
6. Ask: **"Which subscriptions am I paying for, and what do they cost a month?"** (`recurring_payments`)
7. Ask: **"Compare my spending this month with last month."** (`monthly_cashflow`, `months=2`)
8. Optional: show the tool-call panel so viewers see Grok calling Grokzo.

Keep it under a minute for the GIF. Export at 1280 px wide or less; save as `docs/assets/demo.gif` and update the
README placeholder.

## Before publishing any image

- It came from a demo-mode instance (check `/monzo/connect` says demo mode).
- No browser tabs, bookmarks, notifications or other accounts visible.
- No real hostname you do not want public, no tokens, no `.env`.
