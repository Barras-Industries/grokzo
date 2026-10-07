"""The only interface the rest of Grokzo uses to reach a bank.

It is read-only by construction: there is no method that can move money, and adapters must not add one.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime
from typing import Protocol

from grokzo.bank.models import Account, Balance, Pot, Transaction


class BankError(Exception):
    """Base class for provider failures surfaced to tools as a short, non-sensitive message."""


class BankAuthError(BankError):
    """The bank rejected our credentials (expired, revoked, or never connected)."""


class BankUnavailable(BankError):
    """The bank API could not be reached or returned a server error."""


class BankRateLimited(BankError):
    pass


class ReadOnlyBankProvider(Protocol):
    name: str

    async def accounts(self) -> list[Account]: ...

    async def balance(self, account_id: str) -> Balance: ...

    async def pots(self, account_id: str) -> list[Pot]: ...

    def transactions(
        self, account_id: str, since: datetime | str | None = None, before: datetime | None = None
    ) -> AsyncIterator[Transaction]:
        """Yield transactions oldest first, paging internally."""
        ...

    async def transaction(self, transaction_id: str) -> Transaction: ...
