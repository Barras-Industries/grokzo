"""The public site around the landing page: /docs, /privacy, /security, robots.txt and sitemap.xml.

Server-rendered, no JavaScript, no cookies, no tracking. The pages reuse the landing page's stylesheet so the whole
public site looks the same. Facts come from README.md and docs/; links to the Markdown docs appear only when
GROKZO_REPO_URL is set (the same rule as the landing page).
"""

from __future__ import annotations

import re
from functools import cache
from html import escape
from importlib import resources
from pathlib import Path

STATIC = Path(str(resources.files("grokzo.server") / "static"))

# Public pages: indexed, cacheable, listed in the sitemap.
PUBLIC_PAGES = ("/", "/docs", "/privacy", "/security")
# Everything else on the site that a crawler has no business in.
PRIVATE_PREFIXES = ("/owner", "/oauth", "/monzo", "/mcp")

AFFILIATION = "Grokzo is an independent open-source project. Not affiliated with or endorsed by Monzo or xAI."

EXTRA_CSS = """
.doc>*{max-width:46rem}
.doc .hero{padding-left:0;padding-right:0}
.doc h1{font-size:clamp(2.6rem,9vw,5rem)}
.doc section h2{font-size:clamp(1.6rem,4.5vw,2.4rem)}
.doc h3{font:500 .8rem/1.4 var(--mono);letter-spacing:.08em;text-transform:uppercase;margin:2rem 0 .5rem}
.doc p,.doc li,.doc dd{color:var(--muted)}
.doc ul,.doc ol{padding-left:1.25rem}
.doc li{margin:.35rem 0}
.doc pre{margin:.75rem 0 1rem}
.doc dl{margin:0}
.doc dt{font-weight:600;margin-top:1rem}
.doc dd{margin:.25rem 0 0}
.doc .more{font:500 .75rem/1.6 var(--mono);letter-spacing:.06em;text-transform:uppercase;margin-top:1.5rem}
.doc .toc{list-style:none;padding:0;display:grid;gap:1px;background:var(--line);border:1px solid var(--line)}
.doc .toc li{background:var(--raised);margin:0}
.doc .toc a{display:block;padding:.75rem 1rem;min-height:44px}
.doc address{font-style:normal;color:var(--muted)}
.fields dt code{overflow-wrap:anywhere}
code{overflow-wrap:anywhere}
"""


@cache
def site_css() -> str:
    """The landing page's own stylesheet plus the few rules the text pages and the wider nav need."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    m = re.search(r"<style>(.*?)</style>", html, re.S)
    return (m.group(1) if m else "") + EXTRA_CSS


def _repo(repo_url: str | None) -> str | None:
    return escape(repo_url, quote=True) if repo_url else None


def doc_link(repo_url: str | None, path: str, label: str | None = None) -> str:
    """Link to a Markdown file on GitHub, or say plainly that the repository is not public yet."""
    r = _repo(repo_url)
    name = escape(label or path)
    if r:
        return f'<a href="{r}/blob/main/{escape(path, quote=True)}">{name} on GitHub</a>'
    return f"{name} in the source repository (not public yet)"


def nav(repo_url: str | None, current: str = "") -> str:
    items = [("/#how", "How"), ("/security", "Security"), ("/docs", "Docs"), ("/#start", "Get started")]
    links = "".join(
        f'<a href="{href}"{" aria-current=page" if href == current else ""}>{label}</a>' for href, label in items
    )
    r = _repo(repo_url)
    if r:
        links += f'<a href="{r}">GitHub</a>'
    return f'<nav aria-label="Main">{links}</nav>'


def footer(repo_url: str | None) -> str:
    links = '<a href="/docs">Docs</a><a href="/privacy">Privacy</a><a href="/security">Security</a>'
    r = _repo(repo_url)
    if r:
        links += f'<a href="{r}">GitHub</a>'
    return (
        '<footer><div class="wrap">'
        f'<nav aria-label="Footer">{links}</nav>'
        f"<p>{AFFILIATION}</p>"
        "<p>Fonts: Archivo and IBM Plex Mono, SIL Open Font License.</p>"
        "</div></footer>"
    )


def page(path: str, title: str, description: str, body: str, repo_url: str | None) -> str:
    return f"""<!doctype html>
<html lang="en-GB">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{escape(title)} · Grokzo</title>
<meta name="description" content="{escape(description, quote=True)}">
<meta name="theme-color" content="#F5F3EC" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#0A0A0A" media="(prefers-color-scheme: dark)">
<link rel="icon" href="/assets/icon.svg" type="image/svg+xml">
<link rel="preload" href="/assets/archivo.woff2" as="font" type="font/woff2" crossorigin>
<style>{site_css()}</style>
</head>
<body>
<a class="skip" href="#main">Skip to content</a>
<header class="top"><div class="wrap">
  <a class="brand" href="/" aria-label="Grokzo home"><i aria-hidden="true"></i>Grokzo</a>
  {nav(repo_url, path)}
</div></header>
<main id="main"><div class="wrap doc">
{body}
</div></main>
{footer(repo_url)}
</body>
</html>
"""


def _clone(repo_url: str | None) -> str:
    r = _repo(repo_url)
    return f"{r}.git" if r else "&lt;repository not yet published&gt;"


def _more(*links: str) -> str:
    return f'<p class="more">Full guide: {" · ".join(links)}</p>'


# ----------------------------------------------------------------------------- /docs


def render_docs(repo_url: str | None) -> str:
    def more(*paths: str) -> str:
        return _more(*(doc_link(repo_url, p) for p in paths))

    body = f"""<div class="hero">
  <p class="label">Setup guide</p>
  <h1>Docs</h1>
  <p class="lede">How to try Grokzo with invented data, run your own copy on your Monzo account, connect Grok, and
  keep it running. You need a terminal and Docker.</p>
</div>
<ol class="toc" aria-label="On this page">
  <li><a href="#demo">1. Try the demo</a></li>
  <li><a href="#run">2. Run your own</a></li>
  <li><a href="#grok">3. Connect Grok</a></li>
  <li><a href="#running">4. Keep it running</a></li>
  <li><a href="#trouble">5. Troubleshooting</a></li>
</ol>

<section id="demo" aria-labelledby="demo-h">
  <p class="label">Step 1</p>
  <h2 id="demo-h">Try the demo</h2>
  <p>You need Docker only. No bank, no domain, no accounts. The demo serves invented transactions and never contacts
  Monzo.</p>
  <pre><code>git clone {_clone(repo_url)} grokzo &amp;&amp; cd grokzo
scripts/try-demo.sh</code></pre>
  <p>The script starts Grokzo behind a temporary public HTTPS address (a Cloudflare quick tunnel). It prints the
  address, a token and a passphrase. Give the address and the token to Grok, then ask “What did I spend
  yesterday?”</p>
  <ul>
    <li><code>scripts/try-demo.sh --local</code> runs it on <code>http://localhost:8000</code> only, for curl or
    MCP Inspector. Grok cannot reach localhost.</li>
    <li><code>scripts/try-demo.sh --stop</code> removes the demo.</li>
  </ul>
  {more("README.md", "docs/DEMO.md")}
</section>

<section id="run" aria-labelledby="run-h">
  <p class="label">Step 2</p>
  <h2 id="run-h">Run your own</h2>
  <p>Grokzo is for your own Monzo account only. Monzo says its Developer API is not suitable for public
  applications.</p>
  <h3>Create a Monzo OAuth client</h3>
  <ol>
    <li>Sign in at <a href="https://developers.monzo.com/">developers.monzo.com</a> with your Monzo email address.
    Approve the login in the Monzo app if it asks.</li>
    <li>Open <strong>Clients</strong> and choose <strong>New OAuth Client</strong>.</li>
    <li>Set the redirect URL to <code>https://&lt;your-host&gt;/monzo/callback</code>. It must match
    <code>GROKZO_PUBLIC_URL</code> plus <code>/monzo/callback</code> exactly.</li>
    <li>Set confidentiality to <strong>Confidential</strong>. Only confidential clients get refresh tokens.</li>
    <li>Save, then copy the client ID and the client secret.</li>
  </ol>
  <h3>Configure .env</h3>
  <pre><code>cp .env.example .env &amp;&amp; chmod 600 .env
docker build -t grokzo:local .
docker run --rm grokzo:local grokzo gen-secrets   # paste the values into .env</code></pre>
  <p>In <code>.env</code> set at least <code>GROKZO_PUBLIC_URL</code> (your <code>https://</code> address),
  <code>GROKZO_DOMAIN</code>, <code>GROKZO_SECRET_KEY</code>, <code>GROKZO_OWNER_PASSWORD</code>,
  <code>MONZO_CLIENT_ID</code> and <code>MONZO_CLIENT_SECRET</code>. Set <code>GROKZO_STATIC_TOKENS</code> only if
  you will use Grok Bot with a static token or the xAI API. Never commit <code>.env</code> or paste its values into
  chat or tickets.</p>
  <h3>Start it with Docker Compose</h3>
  <p>On a server with ports 80 and 443 open, Caddy gets the TLS certificate for you:</p>
  <pre><code>docker compose up -d --build
curl -s https://&lt;your-host&gt;/healthz      # {{"status":"ok"}}</code></pre>
  <h3>Host it at home with Cloudflare Tunnel</h3>
  <p>Grok runs in the cloud, so it cannot reach <code>localhost</code> or private addresses. A Cloudflare Tunnel
  gives a home machine a public HTTPS address with no open ports. It is free with a domain on Cloudflare.</p>
  <ol>
    <li>In Cloudflare Zero Trust, go to Networks, then Tunnels. Create a tunnel and add a public hostname with
    service <code>http://grokzo:8000</code>.</li>
    <li>Copy the tunnel token into <code>.env</code> as <code>CLOUDFLARE_TUNNEL_TOKEN</code>.</li>
    <li>Start it:</li>
  </ol>
  <pre><code>docker compose -f deploy/compose.tunnel.yml --env-file .env up -d --build</code></pre>
  <p>An existing Traefik works too: <code>deploy/compose.traefik.yml</code>.</p>
  <h3>Connect Monzo, then approve in the app straight away</h3>
  <ol>
    <li>Have your phone with the Monzo app in your hand.</li>
    <li>Open <code>https://&lt;your-host&gt;/monzo/connect</code>, sign in as the owner and press
    <strong>Connect Monzo</strong>.</li>
    <li>Log in at Monzo, then <strong>approve Grokzo in the Monzo app at once</strong>. Monzo allows the full-history
    import only in the first 5 minutes. After that, only the last 90 days.</li>
    <li>Reload <code>/monzo/connect</code>. It should show <code>access: approved</code> and
    <code>import status: done</code>.</li>
  </ol>
  {more("docs/MONZO-SETUP.md", "docs/DEPLOYMENT.md")}
</section>

<section id="grok" aria-labelledby="grok-h">
  <p class="label">Step 3</p>
  <h2 id="grok-h">Connect Grok</h2>
  <p>Grok reaches Grokzo at <code>https://&lt;your-host&gt;/mcp</code> (Streamable HTTP). It must be public HTTPS.</p>
  <h3>grok.com connector</h3>
  <ol>
    <li>Go to grok.com/connectors (on mobile: Settings, then Connectors).</li>
    <li>Choose <strong>New Connector</strong>, then <strong>Custom</strong>. Name it Grokzo and enter
    <code>https://&lt;your-host&gt;/mcp</code>. If asked for a transport, choose Streamable HTTP.</li>
    <li>Choose OAuth for authentication.</li>
    <li>Your browser opens your Grokzo. Sign in, check the <strong>Approve read access</strong> page, then press
    <strong>Allow read access</strong>. Do this only if you just started the connection in Grok.</li>
    <li>Ask “What’s my Monzo balance?” to check.</li>
  </ol>
  <p>If the form asks for a client ID instead, use <code>grok</code>, leave the client secret blank and use scope
  <code>monzo:read</code>.</p>
  <h3>Grok Bot</h3>
  <p><strong>With OAuth (recommended):</strong> tell the bot “Add this MCP server: https://&lt;your-host&gt;/mcp”.
  Click <strong>Authorize</strong> on the card it shows, then sign in and approve as above.</p>
  <p><strong>With a static token:</strong> put a token from <code>grokzo gen-secrets</code> in
  <code>GROKZO_STATIC_TOKENS</code> and restart. Then give the bot the <code>/mcp</code> address and ask it to send
  your token as a bearer token in the Authorization header. A static token skips the approval page, so keep it
  secret.</p>
  <p>Grokzo’s OAuth has been tested in-process and with the official MCP Python client. It has not yet been tested
  against real Grok.</p>
  {more("docs/GROK-CONNECTOR.md")}
</section>

<section id="running" aria-labelledby="running-h">
  <p class="label">Step 4</p>
  <h2 id="running-h">Keep it running</h2>
  <h3>Backups</h3>
  <p>The database holds every transaction Grokzo has seen. It is the only copy of anything older than Monzo’s 90-day
  window. <code>scripts/backup.sh</code> takes a consistent copy and encrypts it with
  <a href="https://age-encryption.org/">age</a> to a public key, so the server can write backups but cannot read
  them. Make the key pair on your own machine and copy only the public key to the server.</p>
  <pre><code>age-keygen -o grokzo-backup.key                         # on YOUR machine
age-keygen -y grokzo-backup.key &gt; /etc/grokzo-backup.pub   # copy only this file to the server
scripts/backup.sh grokzo-grokzo-1 /var/backups/grokzo /etc/grokzo-backup.pub 30</code></pre>
  <p>Run it daily and copy the <code>.age</code> files off the machine. Test a restore on your own machine:</p>
  <pre><code>scripts/backup.sh --verify grokzo-&lt;stamp&gt;.sqlite3.age grokzo-backup.key</code></pre>
  <p>Keep <code>GROKZO_SECRET_KEY</code> separately, for example in a password manager.</p>
  <h3>Updates</h3>
  <pre><code>cd /opt/grokzo &amp;&amp; git pull &amp;&amp; GROKZO_BUILD_COMMIT=$(git rev-parse HEAD) docker compose up -d --build</code></pre>
  <p>The commit then shows as <code>build_commit</code> in <code>/health</code>, so you can check what is running.</p>
  <h3>Status, revoking and disconnecting</h3>
  <pre><code>docker compose exec grokzo grokzo status             # health report
docker compose exec grokzo grokzo revoke-all         # disconnect every OAuth client
docker compose exec grokzo grokzo monzo-disconnect   # forget the Monzo tokens</code></pre>
  <p>After <code>revoke-all</code>, Grok must reconnect and you approve again. Run it if you think your owner
  passphrase has leaked, or if your Grok or X account was taken over.</p>
  {more("docs/DEPLOYMENT.md")}
</section>

<section id="trouble" aria-labelledby="trouble-h">
  <p class="label">Step 5</p>
  <h2 id="trouble-h">Troubleshooting</h2>
  <dl>
    <dt>Grok says it cannot reach the server</dt>
    <dd>Run <code>curl https://&lt;host&gt;/healthz</code> from outside your network. Check DNS, TLS, the firewall or
    the tunnel.</dd>
    <dt>Grok never asks you to sign in</dt>
    <dd>Check that <code>curl -i https://&lt;host&gt;/mcp</code> shows a <code>WWW-Authenticate</code> header with
    <code>resource_metadata</code>, and that <code>GROKZO_PUBLIC_URL</code> matches the host exactly.</dd>
    <dt>“redirect_uri not allowed”</dt>
    <dd>Grok used a callback Grokzo does not know. Add it to <code>GROKZO_EXTRA_REDIRECT_URIS</code> and restart.</dd>
    <dt>“Request expired” on the approval page</dt>
    <dd>The request lasts 10 minutes and is lost on restart. Start again from Grok.</dd>
    <dt>421 or 403 from /mcp</dt>
    <dd>The Host header does not match <code>GROKZO_PUBLIC_URL</code>.</dd>
    <dt>429</dt>
    <dd>The rate limit (<code>GROKZO_RATE_LIMIT_PER_MINUTE</code>, per client address). Wait a minute.</dd>
    <dt>Tools say Monzo has not granted access</dt>
    <dd>Approve, or re-approve, Grokzo in the Monzo app. Monzo asks again roughly every 90 days.</dd>
    <dt>Only 90 days of history</dt>
    <dd>The 5-minute window was missed. Disconnect, reconnect and approve in the app at once.</dd>
    <dt>“Network error” after the Monzo login</dt>
    <dd>The redirect URL on the Monzo client does not exactly match <code>/monzo/callback</code> on your host.</dd>
  </dl>
  <p>Logs: <code>docker compose logs -f grokzo</code>. They show method, path, status and timing, never query strings,
  amounts or tokens, so you can share them when you ask for help.</p>
  {more("docs/GROK-CONNECTOR.md", "docs/MONZO-SETUP.md")}
</section>"""
    return page(
        "/docs",
        "Docs: set up Grokzo",
        "How to try Grokzo with invented data, run it on your own Monzo account with Docker, connect Grok, and keep "
        "it running.",
        body,
        repo_url,
    )


# ----------------------------------------------------------------------------- /privacy

# What each tool returns to Grok, from docs/SECURITY.md ("What Grok receives").
GROK_FIELDS = (
    (
        "get_accounts",
        "Account id, type, description, owner names, currency, opened date, closed flag, time zone.",
    ),
    ("get_balance", "For each account: id, type, balance, total including pots, spent today."),
    ("get_pots", "Pot id, account id, name, balance, goal, percent of goal, type, deleted flag, total."),
    (
        "get_transactions, search_transactions, largest_transactions",
        "For each transaction: id, local date and time, amount, direction, display name (merchant, counterparty or "
        "description), category, status, foreign amount, internal-transfer flag and notes. Also the period, totals "
        "and counts.",
    ),
    (
        "get_transaction",
        "All of the above, plus account id, full timestamp, settlement time, raw description, merchant details "
        "(id, name, category, address, online flag, website, emoji), counterparty name, decline reason, top-up flag, "
        "pot id, payment scheme, category splits and tags.",
    ),
    (
        "spending_by_merchant, spending_by_category",
        "Group name, spent, refunded, net, count, first and last date, up to 3 example transaction ids, totals.",
    ),
    ("monthly_cashflow", "For each month: money in, money out, net, counts, pot moves, top 5 categories."),
    (
        "recurring_payments",
        "Name, category, cadence, typical amount, monthly estimate, payments seen, first and last date, next "
        "expected, active flag, confidence, last transaction id.",
    ),
    (
        "Every result with history",
        "Earliest stored date, number of stored transactions, last sync time, and a warning if Monzo could not be "
        "refreshed.",
    ),
)


def render_privacy(repo_url: str | None) -> str:
    r = _repo(repo_url)
    rows = "".join(f"<dt><code>{escape(t)}</code></dt><dd>{escape(f)}</dd>" for t, f in GROK_FIELDS)
    if r:
        general = f'Open an issue on <a href="{r}/issues">GitHub</a>.'
        security = (
            f'Follow the steps in <a href="{r}/blob/main/SECURITY.md">SECURITY.md</a>: email the maintainer privately. '
            "Do not open a public issue for a security problem."
        )
    else:
        general = "Open an issue in the source repository once it is public."
        security = (
            "Follow the steps in SECURITY.md in the source repository (not public yet): email the maintainer "
            "privately. Do not open a public issue for a security problem."
        )
    body = f"""<div class="hero">
  <p class="label">Privacy notice</p>
  <h1>Privacy</h1>
  <p class="lede">What this site records about you, what Grokzo sends to Grok, and who to contact.</p>
</div>

<section aria-labelledby="who-h">
  <h2 id="who-h">Who runs this site</h2>
  <p>Barras Industries Ltd runs grokzo.barrasindustries.com.</p>
  <address>Barras Industries Ltd<br>Company number 15954079<br>Carlisle House, Carlisle Street<br>Goole, DN14 5DS
  <br>United Kingdom</address>
  <p>Grokzo is open-source software. Anyone can run their own copy. If you reached this page at a different address,
  someone else runs that copy, and this notice does not cover it.</p>
</section>

<section aria-labelledby="demo-h">
  <h2 id="demo-h">This site is a demo</h2>
  <p>This copy of Grokzo has one owner and serves invented data. You cannot connect a bank account here. We never
  collect your bank data.</p>
</section>

<section aria-labelledby="visit-h">
  <h2 id="visit-h">What we record when you visit</h2>
  <ul>
    <li><strong>A log line for each request.</strong> It holds the time, the method, the path (such as
    <code>/docs</code>), the response status and how long the response took. It does not hold your IP address, the
    query string, cookies or your browser details.</li>
    <li><strong>Your IP address, in memory only, for the rate limit.</strong> To stop abuse, the server counts your
    requests per minute by IP address. It keeps this count in memory. It never writes it to disk or to the logs. A
    restart clears it.</li>
    <li><strong>Failed owner sign-ins.</strong> If someone enters a wrong owner passphrase, the server counts the
    failures by IP address in memory, over 15 minutes, to block guessing. A restart clears it.</li>
    <li><strong>Request counts.</strong> The server keeps running totals of responses by status code. These contain
    nothing about you.</li>
  </ul>
  <h3>Cookies</h3>
  <p>The public pages set no cookies. They have no analytics, no adverts, no tracking and no third-party scripts or
  fonts. Only the owner gets cookies. One keeps them signed in for 15 minutes. Short-lived ones protect the
  sign-in and the Monzo connection steps.</p>
</section>

<section aria-labelledby="grok-h">
  <h2 id="grok-h">What Grokzo sends to Grok</h2>
  <p>When the owner connects Grok, Grok calls Grokzo’s tools. Each tool result goes to Grok, so xAI processes it
  under its own terms. On this site the results contain invented data only.</p>
  <dl class="fields">{rows}</dl>
  <h3>What never leaves the server</h3>
  <ul>
    <li>The Monzo tokens.</li>
    <li>The sort code and the full account number.</li>
    <li>Monzo’s raw metadata for a transaction.</li>
    <li>Anything in the server’s configuration file (<code>.env</code>).</li>
  </ul>
</section>

<section aria-labelledby="self-h">
  <h2 id="self-h">If you run your own copy</h2>
  <p>You run it on your own server, and you control your own data. Your copy sends nothing to Barras Industries.
  It talks only to Monzo, to your own sign-in provider if you set one up, and to Grok when you connect Grok. Tool
  results still go to Grok, and so to xAI.</p>
</section>

<section aria-labelledby="aff-h">
  <h2 id="aff-h">Not Monzo, not xAI</h2>
  <p>Grokzo is an independent project. It is not affiliated with, endorsed by or sponsored by Monzo Bank Ltd or
  xAI.</p>
</section>

<section aria-labelledby="contact-h">
  <h2 id="contact-h">Contact us</h2>
  <ul>
    <li><strong>General questions:</strong> {general}</li>
    <li><strong>Security problems:</strong> {security}</li>
  </ul>
  <p>Please never send real financial data or real tokens.</p>
</section>"""
    return page(
        "/privacy",
        "Privacy",
        "Plain-language privacy notice for the Grokzo site: what we record when you visit, what Grokzo sends to "
        "Grok, and how to contact us.",
        body,
        repo_url,
    )


# ----------------------------------------------------------------------------- /security


def render_security(repo_url: str | None) -> str:
    r = _repo(repo_url)
    if r:
        report = (
            f'Report security problems privately, as described in <a href="{r}/blob/main/SECURITY.md">SECURITY.md'
            "</a>: email the maintainer with “Grokzo security” in the subject. Do not open a public issue."
        )
    else:
        report = (
            "Report security problems privately, as described in SECURITY.md in the source repository (not public "
            "yet): email the maintainer with “Grokzo security” in the subject. Do not open a public issue."
        )
    body = f"""<div class="hero">
  <p class="label">Security</p>
  <h1>Security</h1>
  <p class="lede">Grokzo exposes bank data to Grok on purpose. This page says how it limits what can happen, and how
  to report a problem.</p>
</div>

<section aria-labelledby="ro-h">
  <h2 id="ro-h">Read-only design</h2>
  <ul>
    <li>No tool can move money. The tools read accounts, balances, pots and transactions, and summarise them.</li>
    <li>The Monzo connection allows six read endpoints and the OAuth token exchange. It refuses everything else
    before a request leaves the process: payments, pot deposits and withdrawals, transaction edits, feed items,
    webhooks and attachments. Tests enforce this.</li>
    <li>Only the owner can connect a client. Grok gets an authorisation code only after the owner signs in and
    presses <strong>Allow read access</strong>.</li>
  </ul>
</section>

<section aria-labelledby="tok-h">
  <h2 id="tok-h">Token storage</h2>
  <ul>
    <li>Tokens Grokzo issues to Grok are stored only as SHA-256 hashes. A database leak does not reveal them.</li>
    <li>Monzo needs its real tokens on every request, so Grokzo encrypts them in the database with a key from
    <code>GROKZO_SECRET_KEY</code>. The database alone does not reveal them; the database plus <code>.env</code>
    does.</li>
    <li>Transaction history is plain text in the database. Encrypt the disk and the backups
    (<code>scripts/backup.sh</code> does).</li>
    <li>Secrets live only in the environment, never in the repository. Logs hold method, path, status and tool names,
    never query strings, amounts, merchants or tokens.</li>
  </ul>
</section>

<section aria-labelledby="risk-h">
  <h2 id="risk-h">What is left over</h2>
  <ul>
    <li>Tool results go to Grok, and so to xAI. See the <a href="/privacy">privacy notice</a> for the exact
    fields.</li>
    <li>The approval page is the trust root. Approve only when you just started a connection.
    <code>grokzo revoke-all</code> removes every grant.</li>
    <li>The Monzo token itself is not limited to reading. Anyone who controls the server, or has the database and
    <code>GROKZO_SECRET_KEY</code>, has that token.</li>
  </ul>
</section>

<section aria-labelledby="report-h">
  <h2 id="report-h">Report a problem</h2>
  <p>{report}</p>
  <p>Never include real financial data or real tokens in a report. This is a one-person project, so fixes are best
  effort.</p>
  {_more(doc_link(repo_url, "SECURITY.md"), doc_link(repo_url, "docs/SECURITY.md", "threat model"))}
</section>"""
    return page(
        "/security",
        "Security",
        "How Grokzo keeps Monzo access read-only, how it stores tokens, and how to report a security problem.",
        body,
        repo_url,
    )


# ----------------------------------------------------------------------------- crawlers


def robots_txt(public_url: str) -> str:
    base = public_url.rstrip("/")
    lines = ["User-agent: *"]
    lines += [f"Allow: {p}" for p in PUBLIC_PAGES]
    lines += [f"Disallow: {p}" for p in PRIVATE_PREFIXES]
    lines += ["", f"Sitemap: {base}/sitemap.xml", ""]
    return "\n".join(lines)


def sitemap_xml(public_url: str) -> str:
    base = escape(public_url.rstrip("/"))
    urls = "".join(f"<url><loc>{base}{p}</loc></url>" for p in PUBLIC_PAGES)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>\n'
    )
