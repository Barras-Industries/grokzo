"""Keep the local transaction archive in step with the bank.

- `backfill()` walks full history (call it straight after the user approves in the Monzo app: Monzo only allows
  full history for 5 minutes after approval, then the last 90 days).
- `refresh()` re-reads a trailing window so pending transactions that settle, and category/notes edits, are
  picked up. It runs before tool calls when the archive is older than `max_age`.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from grokzo.bank.models import Account
from grokzo.bank.provider import BankError
from grokzo.storage.db import Database

log = logging.getLogger("grokzo.sync")

TRAILING_WINDOW = timedelta(days=14)


@dataclass
class SyncResult:
    accounts: int = 0
    inserted: int = 0
    updated: int = 0
    full_history: bool = False

    def as_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


class SyncService:
    def __init__(self, provider: Any, db: Database, max_age: timedelta = timedelta(minutes=5)) -> None:
        self.provider = provider
        self.db = db
        self.max_age = max_age
        self._lock = asyncio.Lock()
        self._accounts: list[Account] | None = None
        self._accounts_at = 0.0

    async def accounts(self, include_closed: bool = False) -> list[Account]:
        if self._accounts is None or time.monotonic() - self._accounts_at > 600:
            self._accounts = await self.provider.accounts()
            self._accounts_at = time.monotonic()
        return [a for a in self._accounts if include_closed or not a.closed]

    def last_sync(self) -> datetime | None:
        v = self.db.get_meta("last_sync_ok")
        return datetime.fromisoformat(v) if v else None

    async def ensure_fresh(self) -> None:
        last = self.last_sync()
        if last is None or datetime.now(UTC) - last > self.max_age:
            await self.refresh()

    async def refresh(self) -> SyncResult:
        async with self._lock:
            # Another caller may have synced while we waited for the lock.
            last = self.last_sync()
            if last is not None and datetime.now(UTC) - last < timedelta(seconds=30):
                return SyncResult()
            return await self._sync(full=False)

    async def backfill(self) -> SyncResult:
        async with self._lock:
            return await self._sync(full=True)

    async def _sync(self, full: bool) -> SyncResult:
        result = SyncResult(full_history=full)
        started = datetime.now(UTC)
        try:
            accounts = await self.accounts(include_closed=full)
            result.accounts = len(accounts)
            for acc in accounts:
                if full:
                    since: datetime = acc.created - timedelta(days=1)
                else:
                    newest = self.db.newest_transaction(acc.id)
                    since = (
                        datetime.fromisoformat(newest[1]) - TRAILING_WINDOW
                        if newest
                        else started - timedelta(days=89)
                    )
                    # Monzo only serves 90 days after the first 5 minutes; never ask for more.
                    since = max(since, started - timedelta(days=89))
                batch = [item async for item in self.provider.transactions_raw(acc.id, since=since)]
                ins, upd = self.db.upsert_transactions(batch, provider=self.provider.name)
                result.inserted += ins
                result.updated += upd
        except BankError as e:
            self.db.set_meta("last_sync_error", f"{started.isoformat()} {type(e).__name__}: {e}")
            raise
        self.db.set_meta("last_sync_ok", datetime.now(UTC).isoformat())
        if full:
            self.db.set_meta("last_full_backfill", datetime.now(UTC).isoformat())
        self.db.delete_meta("last_sync_error")
        log.info(
            "sync ok full=%s accounts=%d inserted=%d updated=%d",
            full,
            result.accounts,
            result.inserted,
            result.updated,
        )
        return result
