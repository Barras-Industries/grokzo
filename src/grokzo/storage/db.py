"""SQLite storage: the transaction archive, sync state, encrypted secrets and MCP auth state.

One file, WAL mode, one process. Transactions are upserted by id, so re-syncing the same window is idempotent
and a pending transaction is replaced when it settles. Nothing is ever deleted by sync: once Grokzo has seen a
transaction it keeps it, even after it falls outside Monzo's 90-day window.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from grokzo.bank.codec import transaction_from_record, transaction_to_record
from grokzo.bank.models import Transaction

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS secrets (name TEXT PRIMARY KEY, ciphertext BLOB NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS transactions (
    id TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    account_id TEXT NOT NULL,
    created TEXT NOT NULL,          -- ISO 8601 UTC, sortable
    amount INTEGER NOT NULL,        -- signed minor units
    currency TEXT NOT NULL,
    record TEXT NOT NULL,           -- normalised JSON (grokzo.bank.codec)
    raw TEXT,                       -- provider JSON, kept so we can re-normalise later
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS tx_account_created ON transactions (account_id, created);
CREATE TABLE IF NOT EXISTS oauth_clients (client_id TEXT PRIMARY KEY, info TEXT NOT NULL, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS oauth_codes (code_hash TEXT PRIMARY KEY, data TEXT NOT NULL, expires_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS oauth_tokens (
    token_hash TEXT PRIMARY KEY,
    kind TEXT NOT NULL,             -- access | refresh
    client_id TEXT NOT NULL,
    data TEXT NOT NULL,
    expires_at REAL                 -- unix seconds, NULL = no expiry
);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _utc_iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat()


class Database:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(SCHEMA)
            self._conn.execute(
                "INSERT OR IGNORE INTO meta (key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),)
            )

    def close(self) -> None:
        self._conn.close()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, tuple(params)).fetchall()

    def execute(self, sql: str, params: Iterable[Any] = ()) -> int:
        with self._lock:
            return self._conn.execute(sql, tuple(params)).rowcount

    # ---- meta (sync state and the like)
    def get_meta(self, key: str) -> str | None:
        rows = self.query("SELECT value FROM meta WHERE key = ?", (key,))
        return rows[0]["value"] if rows else None

    def set_meta(self, key: str, value: str) -> None:
        self.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def delete_meta(self, key: str) -> None:
        self.execute("DELETE FROM meta WHERE key = ?", (key,))

    # ---- secrets (ciphertext only; encryption lives in grokzo.storage.secrets)
    def get_secret(self, name: str) -> bytes | None:
        rows = self.query("SELECT ciphertext FROM secrets WHERE name = ?", (name,))
        return bytes(rows[0]["ciphertext"]) if rows else None

    def put_secret(self, name: str, ciphertext: bytes) -> None:
        self.execute(
            "INSERT INTO secrets (name, ciphertext, updated) VALUES (?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET ciphertext = excluded.ciphertext, updated = excluded.updated",
            (name, ciphertext, _now()),
        )

    def delete_secret(self, name: str) -> None:
        self.execute("DELETE FROM secrets WHERE name = ?", (name,))

    # ---- transactions
    def upsert_transactions(
        self, items: Iterable[tuple[Transaction, dict[str, Any] | None]], provider: str
    ) -> tuple[int, int]:
        """Insert or update. Returns (inserted, updated)."""
        inserted = updated = 0
        now = _now()
        with self.tx() as c:
            for t, raw in items:
                rec = json.dumps(transaction_to_record(t), separators=(",", ":"), sort_keys=True)
                exists = c.execute("SELECT record FROM transactions WHERE id = ?", (t.id,)).fetchone()
                if exists is None:
                    c.execute(
                        "INSERT INTO transactions (id, provider, account_id, created, amount, currency, record, raw,"
                        " first_seen, last_seen) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            t.id,
                            provider,
                            t.account_id,
                            _utc_iso(t.created),
                            t.amount.minor,
                            t.amount.currency,
                            rec,
                            json.dumps(raw, separators=(",", ":")) if raw is not None else None,
                            now,
                            now,
                        ),
                    )
                    inserted += 1
                else:
                    c.execute(
                        "UPDATE transactions SET account_id = ?, created = ?, amount = ?, currency = ?, record = ?,"
                        " raw = COALESCE(?, raw), last_seen = ? WHERE id = ?",
                        (
                            t.account_id,
                            _utc_iso(t.created),
                            t.amount.minor,
                            t.amount.currency,
                            rec,
                            json.dumps(raw, separators=(",", ":")) if raw is not None else None,
                            now,
                            t.id,
                        ),
                    )
                    if exists["record"] != rec:
                        updated += 1
        return inserted, updated

    def transactions(
        self,
        account_ids: Iterable[str] | None = None,
        since: datetime | None = None,
        before: datetime | None = None,
    ) -> list[Transaction]:
        """Transactions newest first, filtered by account and [since, before)."""
        sql = "SELECT record FROM transactions WHERE 1=1"
        params: list[Any] = []
        ids = list(account_ids) if account_ids is not None else None
        if ids is not None:
            if not ids:
                return []
            sql += f" AND account_id IN ({','.join('?' * len(ids))})"
            params += ids
        if since is not None:
            sql += " AND created >= ?"
            params.append(_utc_iso(since))
        if before is not None:
            sql += " AND created < ?"
            params.append(_utc_iso(before))
        sql += " ORDER BY created DESC, id DESC"
        return [transaction_from_record(json.loads(r["record"])) for r in self.query(sql, params)]

    def transaction(self, transaction_id: str) -> Transaction | None:
        rows = self.query("SELECT record FROM transactions WHERE id = ?", (transaction_id,))
        return transaction_from_record(json.loads(rows[0]["record"])) if rows else None

    def newest_transaction(self, account_id: str) -> tuple[str, str] | None:
        rows = self.query(
            "SELECT id, created FROM transactions WHERE account_id = ? ORDER BY created DESC, id DESC LIMIT 1",
            (account_id,),
        )
        return (rows[0]["id"], rows[0]["created"]) if rows else None

    def stats(self) -> dict[str, Any]:
        row = self.query("SELECT COUNT(*) AS n, MIN(created) AS oldest, MAX(created) AS newest FROM transactions")[0]
        return {"transactions": row["n"], "oldest": row["oldest"], "newest": row["newest"]}
