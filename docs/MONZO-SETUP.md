# Monzo setup

Grokzo uses the Monzo Developer API with a **confidential** OAuth client. It is for your own account only: Monzo says
the Developer API "is not suitable for building public applications. You may only connect to your own account or
those of a small set of users you explicitly allow."

Facts below are from https://docs.monzo.com/ and the Monzo developer forum; details and sources are in
[research/monzo-api.md](research/monzo-api.md).

## 1. Create the OAuth client

1. Go to https://developers.monzo.com/ and sign in with the email address of your Monzo account. Monzo emails you a
   login link; you may also have to approve the login in the Monzo app.
2. Open **Clients** and choose **New OAuth Client**.
3. Fill in:

   | Field | Value |
   | --- | --- |
   | Name | `Grokzo` (anything you will recognise in the app) |
   | Logo URL | optional |
   | Redirect URLs | `https://<your-host>/monzo/callback` (exactly `GROKZO_PUBLIC_URL` + `/monzo/callback`) |
   | Description | `Personal read-only MCP server` |
   | Confidentiality | **Confidential** |

   Confidential matters: only confidential clients get refresh tokens. Without one, access stops after about six
   hours and you would have to reconnect.
4. Save, then copy the **Client ID** and **Client secret**.

## 2. Configure Grokzo

In `.env` on the server:

```
MONZO_CLIENT_ID=oauth2client_...
MONZO_CLIENT_SECRET=mnzconf....
```

Restart: `docker compose up -d`. Never commit `.env` or paste the secret into chat or tickets.

## 3. Connect, then approve in the app straight away

Have your phone with the Monzo app in your hand before you start.

1. Open `https://<your-host>/monzo/connect` and sign in as the owner.
2. Press **Connect Monzo**. You are sent to `auth.monzo.com`; enter your email and open the magic link Monzo sends.
3. You return to Grokzo's "Now approve in the Monzo app" page.
4. **Open the Monzo app now and approve access** (PIN, fingerprint or Face ID).

Why the hurry: Monzo lets a client fetch full transaction history only for 5 minutes after you approve it in the app;
after that, only the last 90 days. Grokzo starts a background import as soon as it sees the approval (it polls for
up to 5 minutes) and stores everything in SQLite. If you miss the window, Grokzo still works with 90 days, and keeps
everything from then on.

5. Reload `/monzo/connect`. You should see `access: approved`, a count of stored transactions, the earliest date,
   and `import status: done`.

From the command line: `docker compose exec grokzo grokzo status`.

## Keeping it connected

- **Access tokens** last about six hours. Grokzo refreshes them automatically; Monzo refresh tokens are single use, so
  Grokzo stores the new pair before using it.
- **Re-approval every 90 days.** Monzo asks users to re-approve developer apps roughly every 90 days. The exact
  behaviour at the boundary is not documented (forum reports mention `forbidden.insufficient_permissions` or
  `forbidden.verification_required`). When it happens, `/health` shows Monzo unhealthy and tools say that Monzo needs
  re-approval while still answering from stored history. Re-approve in the app (Settings → Manage apps, reported by
  users; unverified), or reconnect at `/monzo/connect`.
- **One token at a time.** Monzo allows one active access token per client and user. Running a second Grokzo, or
  using the same client in the API playground, will log the other one out.
- **Disconnect:** `docker compose exec grokzo grokzo monzo-disconnect` forgets the tokens (stored transactions stay).
  Also remove the app from the Monzo app if you want Monzo's side revoked.

## Troubleshooting (from Monzo forum reports)

| Symptom | What to try |
| --- | --- |
| Creating the client fails or returns 403 | Check the Monzo app for a pending approval request, approve it, try again |
| `auth.monzo.com` shows a spinner forever | Try another browser or a private window; reported intermittently in 2026 |
| "Network error" after login | The redirect URL does not exactly match the one on the client (scheme, host, path, trailing slash) |
| Token exchange fails with `client_not_enabled` | New clients are sometimes stuck as not enabled; wait, or create a new client |
| `/monzo/connect` says waiting for approval | You have not approved in the app yet, or the push notification did not arrive; open the app |
| Only 90 days of history | The 5-minute window was missed. Disconnect, reconnect, approve immediately |

There is no official support channel for the Developer API; the forum is at
https://community.monzo.com/c/uk/developers/43.
