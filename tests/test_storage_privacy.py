"""Storage persistence and idempotence, secret encryption, config, sync, and privacy of logs."""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest
from conftest import STATIC, call_tool, env

from grokzo import config
from grokzo.demo import ACCOUNT_ID, DemoProvider
from grokzo.storage.db import Database
from grokzo.storage.secrets import SecretKeyMismatch, SecretStore
from grokzo.sync import SyncService


async def _demo_items():
    p = DemoProvider(today=date(2026, 10, 6))
    return [item async for item in p.transactions_raw(ACCOUNT_ID)]


async def test_upsert_is_idempotent_and_survives_restart(tmp_path):
    path = tmp_path / "g.sqlite3"
    items = await _demo_items()
    db = Database(path)
    ins, upd = db.upsert_transactions(items, "demo")
    assert ins == len(items) and upd == 0
    assert db.upsert_transactions(items, "demo") == (0, 0)  # duplicate ingestion
    db.close()
    db2 = Database(path)
    assert db2.stats()["transactions"] == len(items)
    t, raw = items[-1]
    settled = replace(t, settled=datetime(2026, 10, 6, 12, tzinfo=UTC), category="shopping")
    assert db2.upsert_transactions([(settled, raw)], "demo") == (0, 1)
    assert db2.transaction(t.id).category == "shopping"
    assert db2.stats()["transactions"] == len(items)


async def test_history_is_never_deleted_by_sync(tmp_path):
    db = Database(tmp_path / "g.sqlite3")
    p = DemoProvider()
    s = SyncService(p, db)
    await s.backfill()
    n = db.stats()["transactions"]
    oldest = db.stats()["oldest"]
    await s._sync(full=False)  # incremental only sees ~90 days
    assert db.stats()["transactions"] == n and db.stats()["oldest"] == oldest
    assert db.get_meta("last_full_backfill")


def test_transactions_query_bounds(tmp_path):
    import asyncio

    db = Database(tmp_path / "g.sqlite3")
    db.upsert_transactions(asyncio.run(_demo_items()), "demo")
    a, b = datetime(2026, 9, 1, tzinfo=UTC), datetime(2026, 10, 1, tzinfo=UTC)
    got = db.transactions(since=a, before=b)
    assert got and all(a <= t.created < b for t in got)
    assert got == sorted(got, key=lambda t: t.created, reverse=True)
    assert db.transactions(account_ids=[]) == []


def test_secrets_are_encrypted_at_rest(tmp_path):
    db = Database(tmp_path / "g.sqlite3")
    SecretStore(db, "k" * 40).put_json("monzo_tokens", {"access_token": "VERY-SECRET-TOKEN"})
    raw = (tmp_path / "g.sqlite3").read_bytes() + (tmp_path / "g.sqlite3-wal").read_bytes()
    assert b"VERY-SECRET-TOKEN" not in raw
    with pytest.raises(SecretKeyMismatch):
        SecretStore(db, "z" * 40).get_json("monzo_tokens")


@pytest.mark.parametrize(
    ("over", "msg"),
    [
        ({"GROKZO_SECRET_KEY": "short"}, "GROKZO_SECRET_KEY"),
        ({"GROKZO_OWNER_PASSWORD": "short"}, "16 characters"),
        ({"GROKZO_PUBLIC_URL": "http://grokzo.example"}, "https"),
        ({"GROKZO_STATIC_TOKENS": "tooshort"}, "32 characters"),
        ({"GROKZO_OWNER_PASSWORD": "", "GROKZO_OIDC_ISSUER": ""}, "GROKZO_OWNER_PASSWORD"),
        ({"GROKZO_OIDC_ISSUER": "https://auth.example/realms/x", "GROKZO_OIDC_CLIENT_ID": "g"}, "ALLOWED_EMAILS"),
    ],
)
def test_config_validation(tmp_path, over, msg):
    with pytest.raises(config.ConfigError) as e:
        config.load(env(tmp_path, **over))
    assert msg in str(e.value)


def test_logs_contain_no_financial_data_or_tokens(client, caplog):
    caplog.set_level(logging.DEBUG)
    for name, args in [
        ("get_balance", {}),
        ("search_transactions", {"query": "jlcpcb"}),
        ("spending_by_merchant", {"period": "all_time"}),
        ("get_transactions", {"period": "last_30_days"}),
        ("recurring_payments", {}),
    ]:
        call_tool(client, STATIC, name, args)
    client.get("/owner/login?next=/x&code=SECRETCODE")
    # httpx/httpx2 records here come from the in-process *test client*; the server silences those loggers.
    text = "\n".join(r.getMessage() for r in caplog.records if not r.name.startswith("httpx"))
    for needle in ("Netflix", "JLCPCB", "jlcpcb", "Tesco", "1842.33", "£", STATIC, "SECRETCODE", "Acme"):
        assert needle not in text, needle
    assert "tool=search_transactions" in text  # tool names and timings are logged


def test_demo_mode_refuses_real_monzo_credentials(tmp_path):
    with pytest.raises(config.ConfigError) as e:
        config.load(env(tmp_path, MONZO_CLIENT_ID="oauth2client_x", MONZO_CLIENT_SECRET="y" * 20))
    assert "GROKZO_DEMO" in str(e.value)


def test_health_reports_mode_and_build(client, monkeypatch):
    monkeypatch.setenv("GROKZO_BUILD_COMMIT", "abc1234")
    body = client.get("/health", headers={"authorization": f"Bearer {STATIC}"}).json()
    assert body["mode"] == "demo" and body["build_commit"] == "abc1234"
    assert body["auth"]["owner_login"] == "passphrase"
    assert body["auth"]["static_tokens_configured"] == 1
