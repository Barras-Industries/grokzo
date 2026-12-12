"""Demo mode stays current on a long-running server: new days appear, pending settles, ids stay put."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from conftest import STATIC, call_tool

from grokzo.demo import ACCOUNT_ID, LONDON, DemoProvider, forget_old_demo_ids
from grokzo.storage.db import Database
from grokzo.sync import SyncService
from grokzo.transactions import periods

PERIODS = ("today", "yesterday", "this_week", "last_7_days", "this_month", "last_month", "last_90_days")


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def _in(db: Database, name: str, today: date) -> list:
    r = periods.named_period(name, today, LONDON)
    return db.transactions(since=r.start, before=r.end)


async def test_demo_history_moves_on_with_the_clock(tmp_path):
    clock = Clock(datetime(2026, 10, 6, 14, tzinfo=LONDON))
    provider = DemoProvider(clock=clock)
    db = Database(tmp_path / "g.sqlite3")
    sync = SyncService(provider, db)
    await sync._sync(full=False)

    before = _in(db, "last_7_days", date(2026, 10, 6))
    assert before
    old_id = before[-1].id
    pending = [t for t in _in(db, "today", date(2026, 10, 6)) if t.settled is None]
    assert pending  # today's card payments have not settled yet

    clock.now += timedelta(days=40)  # the server has kept running for 40 days
    assert provider.today == date(2026, 11, 15)
    await sync._sync(full=False)

    for name in PERIODS:
        assert _in(db, name, provider.today), name
    assert {t.display_name for t in _in(db, "yesterday", provider.today)} >= {"Pret A Manger", "Tesco", "Trainline"}

    # Ids from before the jump still resolve, from storage and from the provider, and are the same transaction.
    assert db.transaction(old_id) == before[-1]
    assert (await provider.transaction(old_id)).id == old_id
    # What was pending on the first day has settled since.
    assert all(db.transaction(t.id).settled is not None for t in pending)


async def test_get_transaction_tool_resolves_an_id_after_the_clock_jumps(settings):
    from starlette.testclient import TestClient

    from grokzo.server.app import create_app

    clock = Clock(datetime.now(UTC) - timedelta(days=40))
    provider = DemoProvider(clock=clock)
    app, _ = create_app(settings, provider=provider)
    with TestClient(app, base_url="http://localhost:8000") as c:
        old = [t async for t in provider.transactions(ACCOUNT_ID)][-1]
        clock.now = datetime.now(UTC)
        res = call_tool(c, STATIC, "get_transactions", {"period": "yesterday"})["result"]["structuredContent"]
        assert res["transactions"]
        detail = call_tool(c, STATIC, "get_transaction", {"transaction_id": old.id})["result"]
        assert not detail.get("isError")
        assert detail["structuredContent"]["transaction"]["id"] == old.id


async def test_same_date_same_history_and_ids_are_stable():
    a = DemoProvider(today=date(2026, 10, 6))
    b = DemoProvider(today=date(2026, 10, 6))
    later = DemoProvider(today=date(2026, 11, 15))
    ra = [r async for _, r in a.transactions_raw(ACCOUNT_ID)]
    assert ra == [r async for _, r in b.transactions_raw(ACCOUNT_ID)]
    cut = datetime(2026, 10, 1, tzinfo=UTC)
    early = [r for r in ra if r["created"] < cut.isoformat()]
    rl = {r["id"]: r for _, r in [x async for x in later.transactions_raw(ACCOUNT_ID, before=cut)]}
    # The same days later on (the window start moved 40 days): same ids, same payments; only settled may change.
    overlap = [r for r in early if r["created"] >= "2025-09-11"]
    assert len(overlap) > 1000 and all(r["id"] in rl for r in overlap)
    assert all({**r, "settled": None} == {**rl[r["id"]], "settled": None} for r in overlap)


async def test_nothing_from_the_future_and_today_is_pending():
    clock = Clock(datetime(2026, 10, 6, 7, 30, tzinfo=LONDON))
    p = DemoProvider(clock=clock)
    txs = [t async for t in p.transactions(ACCOUNT_ID)]
    assert all(t.created <= clock.now for t in txs)
    assert all(t.settled is None for t in txs if t.created.astimezone(LONDON).date() == date(2026, 10, 6))


async def test_unknown_demo_ids_are_not_found():
    import pytest

    from grokzo.bank.provider import BankError

    p = DemoProvider(today=date(2026, 10, 6))
    for bad in ("tx_demo2026100699", "tx_demo2026130101", "tx_demo2026120101", "tx_demo00000001"):
        with pytest.raises(BankError):
            await p.transaction(bad)


def test_old_demo_ids_are_forgotten_but_nothing_else(tmp_path):
    import asyncio

    db = Database(tmp_path / "g.sqlite3")
    p = DemoProvider(today=date(2026, 10, 6))
    items = asyncio.run(_collect(p))
    (t0, r0), (t1, r1) = items[0], items[1]
    from dataclasses import replace

    db.upsert_transactions([(t0, r0), (replace(t1, id="tx_demo00000001"), r1)], "demo")
    db.upsert_transactions([(replace(t1, id="tx_0000realmonzo"), r1)], "monzo")
    assert forget_old_demo_ids(db) == 1
    assert db.transaction(t0.id) and db.transaction("tx_0000realmonzo") and not db.transaction("tx_demo00000001")


async def _collect(p: DemoProvider) -> list:
    return [x async for x in p.transactions_raw(ACCOUNT_ID)]
