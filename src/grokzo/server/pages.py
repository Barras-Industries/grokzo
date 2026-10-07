"""Tiny server-rendered pages for the owner: sign-in, consent, Monzo connection. No JavaScript.

Styling follows the Barras design language (paper and ink, square corners, condensed caps headings, mono labels)
with Grokzo's own name and no Barras marks.
"""

from __future__ import annotations

from html import escape

CSS = """
@font-face{font-family:Archivo;src:url(/assets/archivo.woff2) format("woff2");font-weight:400 800;font-stretch:62.5% 100%;font-display:swap}
@font-face{font-family:"IBM Plex Mono";src:url(/assets/plex-mono-medium.woff2) format("woff2");font-weight:500;font-display:swap}
:root{--surface:#F5F3EC;--raised:#FFFFFF;--fg:#0A0A0A;--muted:#3D3B36;--subtle:#65615A;--line:#E4E1D6;
--strong:#0A0A0A;--accent:#0A0A0A;--on-accent:#ECE8D8;--error:#C81F14;--ok:#0A7444;color-scheme:light dark}
@media (prefers-color-scheme:dark){:root{--surface:#0A0A0A;--raised:#141414;--fg:#ECE8D8;--muted:#C9C5B8;
--subtle:#908C84;--line:#26261F;--strong:#ECE8D8;--accent:#ECE8D8;--on-accent:#0A0A0A;--error:#F0584E;--ok:#3FB67A}}
*{box-sizing:border-box}body{margin:0;background:var(--surface);color:var(--fg);
font:16px/1.5 Archivo,system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:34rem;margin:0 auto;padding:3rem 1rem}
.mark{font:800 1.1rem/1 Archivo,system-ui;font-stretch:62.5%;letter-spacing:.04em;text-transform:uppercase;border-bottom:2px solid var(--strong);
padding-bottom:.75rem;margin-bottom:2rem;display:flex;gap:.5rem;align-items:center}
.mark i{display:inline-block;width:.8rem;height:.8rem;background:var(--accent)}
h1{font:700 2.4rem/1 Archivo,system-ui;font-stretch:62.5%;text-transform:uppercase;letter-spacing:.01em;margin:0 0 1rem}
.label{font:500 .75rem/1.2 ui-monospace,"IBM Plex Mono",monospace;text-transform:uppercase;letter-spacing:.08em;
color:var(--subtle)}
.card{background:var(--raised);border:1px solid var(--line);padding:1.25rem;margin:1.25rem 0}
p{color:var(--muted)}code{font-family:ui-monospace,"IBM Plex Mono",monospace;font-size:.9em}
input[type=password]{width:100%;padding:.75rem;border:1px solid var(--subtle);background:var(--raised);color:var(--fg);
font:inherit;border-radius:0;margin:.5rem 0 1rem}
button,.button{display:inline-block;min-height:44px;padding:.7rem 1.2rem;border:2px solid var(--accent);
background:var(--accent);color:var(--on-accent);font:600 .9rem/1 Archivo,system-ui;text-transform:uppercase;letter-spacing:.06em;
cursor:pointer;text-decoration:none;border-radius:0}
button.secondary{background:transparent;color:var(--fg)}
button:focus-visible,a:focus-visible,input:focus-visible{outline:2px solid var(--fg);outline-offset:2px}
.row{display:flex;gap:.75rem;flex-wrap:wrap}.error{color:var(--error)}.ok{color:var(--ok)}
ul{padding-left:1.1rem;color:var(--muted)}dl{display:grid;grid-template-columns:auto 1fr;gap:.35rem 1rem;margin:0}
dt{font:500 .75rem/1.6 ui-monospace,monospace;text-transform:uppercase;color:var(--subtle)}dd{margin:0}
footer{margin-top:3rem;font-size:.8rem;color:var(--subtle)}
"""

FOOTER = "Grokzo is an independent open-source project. Not affiliated with or endorsed by Monzo or xAI."


def page(title: str, body: str, status_note: str = "") -> str:
    return f"""<!doctype html>
<html lang="en-GB"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>{escape(title)} · Grokzo</title><style>{CSS}</style></head>
<body><main>
<div class="mark" aria-label="Grokzo"><i aria-hidden="true"></i>Grokzo</div>
{status_note}
{body}
<footer>{FOOTER}</footer>
</main></body></html>"""


def login_page(next_path: str, error: str | None = None, blocked: bool = False) -> str:
    err = f'<p class="error" role="alert">{escape(error)}</p>' if error else ""
    if blocked:
        form = '<p class="error" role="alert">Too many failed attempts. Try again in 15 minutes.</p>'
    else:
        form = f"""<form method="post" action="/owner/login">
<input type="hidden" name="next" value="{escape(next_path)}">
<label class="label" for="pw">Owner passphrase</label>
<input id="pw" name="password" type="password" autocomplete="current-password" required autofocus>
<button type="submit">Sign in</button></form>"""
    return page("Sign in", f"<h1>Sign in</h1><p>Only the owner of this Grokzo can continue.</p>{err}{form}")


def consent_page(client_name: str, redirect_uri: str, request_id: str, csrf: str, signed_in_as: str) -> str:
    return page(
        "Approve read access",
        f"""<h1>Approve read access</h1>
<div class="card">
<p class="label">Requested by</p>
<p><strong>{escape(client_name)}</strong></p>
<p class="label">Return address</p>
<p><code>{escape(redirect_uri)}</code></p>
<p class="label">Grok will be able to</p>
<ul><li>Read your Monzo accounts, balances and pots.</li>
<li>Read and search your transactions.</li></ul>
<p class="label">This connection does not allow</p>
<ul><li>Payments or transfers, including pot deposits and withdrawals.</li>
<li>Changes to your Monzo account or transactions.</li></ul>
</div>
<p>Approving gives Grok access to the read tools listed above. Financial data returned by those tools will be sent to
Grok for processing.</p>
<p>Signed in as <strong>{escape(signed_in_as)}</strong>. Approve only if you started this connection in Grok.</p>
<form method="post" action="/oauth/consent" class="row">
<input type="hidden" name="request" value="{escape(request_id)}">
<input type="hidden" name="csrf" value="{escape(csrf)}">
<button type="submit" name="decision" value="approve">Allow read access</button>
<button type="submit" name="decision" value="deny" class="secondary">Deny</button>
</form>""",
    )


def message_page(title: str, message: str, ok: bool = True) -> str:
    cls = "ok" if ok else "error"
    return page(title, f'<h1>{escape(title)}</h1><p class="{cls}" role="status">{escape(message)}</p>')


def monzo_page(status: dict, csrf: str, configured: bool, demo: bool) -> str:
    rows = "".join(f"<dt>{escape(k)}</dt><dd>{escape(str(v))}</dd>" for k, v in status.items())
    if demo:
        action = "<p>Demo mode is on: Grokzo serves invented data and never contacts Monzo.</p>"
    elif not configured:
        action = '<p class="error">Set MONZO_CLIENT_ID and MONZO_CLIENT_SECRET first (docs/MONZO-SETUP.md).</p>'
    else:
        action = f"""<p>After you sign in at Monzo, <strong>open the Monzo app and approve access straight away</strong>.
Grokzo imports your full history in the first 5 minutes after approval; after that Monzo only allows 90 days.</p>
<form method="post" action="/monzo/connect"><input type="hidden" name="csrf" value="{escape(csrf)}">
<button type="submit">Connect Monzo</button></form>"""
    return page("Monzo connection", f"<h1>Monzo connection</h1><div class='card'><dl>{rows}</dl></div>{action}")
