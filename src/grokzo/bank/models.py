"""Bank-neutral data model.

Everything above this layer (storage, analytics, MCP tools) speaks these types, never Monzo JSON. A future
Open Banking adapter maps its own payloads into the same shapes; the MCP layer does not change.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from grokzo.money import Money

Direction = Literal["debit", "credit"]


@dataclass(frozen=True, slots=True)
class Account:
    id: str
    provider: str  # "monzo", later "openbanking:<aspsp>"
    type: str  # e.g. "uk_retail", "uk_retail_joint"
    description: str
    currency: str
    created: datetime
    closed: bool = False
    owners: tuple[str, ...] = ()
    sort_code: str | None = None
    account_number_last4: str | None = None


@dataclass(frozen=True, slots=True)
class Balance:
    account_id: str
    balance: Money  # what the bank calls the available/current balance
    total_balance: Money  # balance plus pots, where the bank reports it
    spend_today: Money | None
    as_of: datetime


@dataclass(frozen=True, slots=True)
class Pot:
    id: str
    account_id: str
    name: str
    balance: Money
    type: str | None
    goal: Money | None
    created: datetime
    updated: datetime | None
    deleted: bool = False
    locked: bool = False


@dataclass(frozen=True, slots=True)
class Merchant:
    id: str | None
    name: str
    category: str | None = None
    logo: str | None = None
    emoji: str | None = None
    address: str | None = None
    online: bool | None = None
    website: str | None = None


@dataclass(frozen=True, slots=True)
class Transaction:
    id: str
    account_id: str
    amount: Money  # signed: negative = money out
    local_amount: Money  # in the currency the merchant charged
    created: datetime
    settled: datetime | None
    description: str
    category: str | None
    merchant: Merchant | None
    counterparty_name: str | None
    notes: str | None
    declined: bool
    decline_reason: str | None
    is_internal_transfer: bool  # money moving between your own account and pots
    is_top_up: bool
    scheme: str | None
    pot_id: str | None = None
    categories: dict[str, int] = field(default_factory=dict)  # split categories, minor units
    tags: tuple[str, ...] = ()
    metadata: dict[str, str] = field(default_factory=dict)

    @property
    def direction(self) -> Direction:
        return "debit" if self.amount.minor < 0 else "credit"

    @property
    def counts_as_spending(self) -> bool:
        """Real money out: settled or pending debits that are not declines or moves into your own pots."""
        return self.amount.minor < 0 and not self.declined and not self.is_internal_transfer

    @property
    def counts_as_income(self) -> bool:
        return self.amount.minor > 0 and not self.declined and not self.is_internal_transfer

    @property
    def display_name(self) -> str:
        if self.merchant and self.merchant.name:
            return self.merchant.name
        if self.counterparty_name:
            return self.counterparty_name
        return self.description
