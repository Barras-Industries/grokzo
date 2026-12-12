"""The public site: landing, /docs, /privacy, /security, robots.txt and sitemap.xml."""

from __future__ import annotations

import re
import shlex
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

import pytest
from conftest import env
from starlette.testclient import TestClient

from grokzo import config
from grokzo.server import site
from grokzo.server.app import create_app

ROOT = Path(__file__).resolve().parents[1]
PAGES = ("/", "/docs", "/privacy", "/security")
NEW_PAGES = ("/docs", "/privacy", "/security")
REPO = "https://github.com/example/grokzo"
PRIVATE = ("/owner", "/oauth", "/monzo", "/mcp")


@pytest.fixture
def repo_client(tmp_path, demo_provider):
    s = config.load(env(tmp_path, GROKZO_REPO_URL=REPO))
    app, _ = create_app(s, provider=demo_provider)
    with TestClient(app, base_url="http://localhost:8000") as c:
        yield c


class Links(HTMLParser):
    """Collects hrefs, split into the header nav, the footer, and everything else."""

    def __init__(self) -> None:
        super().__init__()
        self.where: list[str] = []
        self.nav: list[str] = []
        self.footer: list[str] = []
        self.all: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("header", "footer"):
            self.where.append(tag)
        if tag == "a" and a.get("href"):
            self.all.append(a["href"])
            if "header" in self.where:
                self.nav.append(a["href"])
            if "footer" in self.where:
                self.footer.append(a["href"])

    def handle_endtag(self, tag):
        if tag in ("header", "footer") and self.where:
            self.where.pop()


def links(html: str) -> Links:
    p = Links()
    p.feed(html)
    return p


@pytest.mark.parametrize("path", NEW_PAGES)
def test_new_pages_are_html_with_security_headers(client, path):
    r = client.get(path)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "no-referrer"
    csp = r.headers["content-security-policy"]
    assert "default-src 'none'" in csp and "frame-ancestors 'none'" in csp and "script-src" not in csp
    # Cacheable like the landing page, and no cookies for visitors.
    assert r.headers["cache-control"] == client.get("/").headers["cache-control"] == "public, max-age=300"
    assert "set-cookie" not in r.headers


@pytest.mark.parametrize("path", PAGES)
def test_every_page_has_basic_metadata_and_no_script(client, repo_client, path):
    for c in (client, repo_client):
        html = c.get(path).text
        assert re.search(r'<html lang="en-GB">', html)
        assert re.search(r"<title>[^<]+</title>", html)
        assert re.search(r'<meta name="description" content="[^"]{30,}">', html)
        assert '<meta name="viewport" content="width=device-width' in html
        assert "<script" not in html.lower()
        assert "{{" not in html
        assert "noindex" not in html
        assert "Not affiliated with or endorsed by Monzo or xAI." in html


def test_public_pages_refuse_a_foreign_host(client):
    for path in (*PAGES, "/robots.txt", "/sitemap.xml"):
        assert client.get(path, headers={"host": "evil.example"}).status_code == 421


def test_new_pages_are_rate_limited(tmp_path, demo_provider):
    s = config.load(env(tmp_path, GROKZO_RATE_LIMIT_PER_MINUTE="5"))
    app, _ = create_app(s, provider=demo_provider)
    with TestClient(app, base_url="http://localhost:8000") as c:
        codes = [c.get("/docs").status_code for _ in range(7)]
    assert codes[:5] == [200] * 5 and codes[-1] == 429


def test_github_links_only_when_repo_url_is_set(client, repo_client):
    for path in PAGES:
        html = client.get(path).text
        assert "github.com" not in html, path
        assert "not public yet" in html, path
        linked = repo_client.get(path).text
        assert f'<a href="{REPO}">GitHub</a>' in linked, path
    docs = repo_client.get("/docs").text
    for doc in ("README.md", "docs/DEMO.md", "docs/MONZO-SETUP.md", "docs/DEPLOYMENT.md", "docs/GROK-CONNECTOR.md"):
        assert f'href="{REPO}/blob/main/{doc}"' in docs
    assert f"git clone {REPO}.git grokzo" in docs
    assert f'href="{REPO}/blob/main/SECURITY.md"' in repo_client.get("/security").text
    privacy = repo_client.get("/privacy").text
    assert f'href="{REPO}/issues"' in privacy and f'href="{REPO}/blob/main/SECURITY.md"' in privacy


def test_every_linked_doc_exists_in_the_repo(repo_client):
    for path in PAGES:
        for href in links(repo_client.get(path).text).all:
            if href.startswith(REPO + "/blob/main/"):
                assert (ROOT / href.removeprefix(REPO + "/blob/main/")).is_file(), href


def test_repo_url_is_escaped():
    nasty = 'https://x.example/a"b<c>&d'
    for render in (site.render_docs, site.render_privacy, site.render_security):
        html = render(nasty)
        assert 'a"b<c>' not in html
        assert "https://x.example/a&quot;b&lt;c&gt;&amp;d" in html
    assert "a&quot;b&lt;c&gt;&amp;d" in site.nav(nasty) and "a&quot;b&lt;c&gt;&amp;d" in site.footer(nasty)


def test_robots_disallows_owner_paths(client):
    r = client.get("/robots.txt")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    lines = r.text.splitlines()
    for p in PRIVATE:
        assert f"Disallow: {p}" in lines
    for p in PAGES:
        assert f"Allow: {p}" in lines
    assert "Sitemap: http://localhost:8000/sitemap.xml" in lines


def test_sitemap_lists_public_pages_under_public_url(tmp_path, demo_provider):
    s = config.load(env(tmp_path, GROKZO_PUBLIC_URL="https://grokzo.example.com"))
    app, _ = create_app(s, provider=demo_provider)
    with TestClient(app, base_url="https://grokzo.example.com") as c:
        r = c.get("/sitemap.xml")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/xml")
    locs = re.findall(r"<loc>([^<]+)</loc>", r.text)
    assert locs == [f"https://grokzo.example.com{p}" for p in PAGES]
    assert not any(p in r.text for p in PRIVATE)


@pytest.mark.parametrize("path", PAGES)
def test_nav_and_footer_links_resolve(client, repo_client, path):
    found = links(repo_client.get(path).text)
    assert [h for h in found.nav if h != "/"] == ["/#how", "/security", "/docs", "/#start", REPO]
    assert found.footer == ["/docs", "/privacy", "/security", REPO]
    for href in {*found.nav, *found.footer, *found.all}:
        if href.startswith("/"):
            target = urlparse(href)
            assert client.get(target.path).status_code == 200, href
            if target.fragment:
                assert f'id="{target.fragment}"' in client.get(target.path).text, href


def test_owner_pages_stay_noindex(client):
    html = client.get("/owner/login").text
    assert '<meta name="robots" content="noindex">' in html


def test_privacy_covers_the_required_points(client):
    html = client.get("/privacy").text
    for text in (
        "Barras Industries Ltd",
        "15954079",
        "Carlisle House, Carlisle Street",
        "DN14 5DS",
        "We never\n  collect your bank data",
        "in memory",
        "The public pages set no cookies",
        "never writes it to disk or to the logs",
        "you control your own data",
        "not affiliated with, endorsed by or sponsored by Monzo Bank Ltd or\n  xAI",
        "The Monzo tokens.",
        "The sort code and the full account number.",
    ):
        assert text in html, text
    for tool in ("get_accounts", "get_balance", "get_pots", "get_transaction", "monthly_cashflow"):
        assert f"<code>{tool}" in html


def test_commands_on_the_docs_page_exist():
    """Every script, compose file and grokzo subcommand the docs page shows is real."""
    html = site.render_docs(REPO)
    cli = (ROOT / "src/grokzo/cli.py").read_text()
    subcommands = set(re.findall(r'add_parser\("([a-z-]+)"', cli))
    blocks = re.findall(r"<pre><code>(.*?)</code></pre>", html, re.S)
    assert blocks
    seen_sub = set()
    for block in blocks:
        for line in block.replace("&amp;", "&").replace("&gt;", ">").replace("&lt;", "<").splitlines():
            words = shlex.split(line.split("#")[0].replace("$(", "").replace(")", ""))
            for word, nxt in zip(words, [*words[1:], ""], strict=True):
                if word.startswith(("scripts/", "deploy/")) or word == ".env.example":
                    assert (ROOT / word).is_file(), word
                if word == "grokzo" and re.fullmatch(r"[a-z][a-z-]*", nxt) and nxt != "grokzo":
                    seen_sub.add(nxt)
    assert {"gen-secrets", "status", "revoke-all", "monzo-disconnect"} <= seen_sub
    assert seen_sub <= subcommands, seen_sub - subcommands
    for flag in ("--local", "--stop"):
        assert flag in (ROOT / "scripts/try-demo.sh").read_text()
    assert "--verify" in (ROOT / "scripts/backup.sh").read_text()
    for var in re.findall(r"<code>((?:GROKZO|MONZO|CLOUDFLARE)_[A-Z_]+)</code>", html):
        assert f"\n{var}=" in (ROOT / ".env.example").read_text(), var


def test_no_credential_shaped_text_in_the_public_pages():
    for render in (site.render_docs, site.render_privacy, site.render_security):
        html = render(REPO)
        assert not re.search(r"(?i)authorization:\s", html)
        assert not re.search(r"Bearer\s+[A-Za-z0-9<$]", html)
        assert not re.search(r"[A-Z_]+=[A-Za-z0-9_-]{8,}", html)
