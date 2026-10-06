"""Pure functions over lists of Transactions: search, aggregation, cashflow, recurring payments.

No I/O here, so it is all unit-testable with synthetic data. Definitions used everywhere:

- spending: money out that is not declined and not a move into one of your own pots.
- income: money in that is not declined and not a move out of one of your own pots (top-ups and refunds count).
- internal transfers (pots) are reported separately, never as spending or income.
"""

from __future__ import annotations

import re
import statistics
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from grokzo.bank.models import Transaction
from grokzo.money import Money

_WORD = re.compile(r"[a-z0-9]+")


def _norm(s: str | None) -> str:
    return " ".join(_WORD.findall((s or "").lower()))


def merchant_key(t: Transaction) -> str:
    if t.merchant and t.merchant.id:
        return t.merchant.id
    return "name:" + _norm(t.display_name)


def category_of(t: Transaction) -> str:
    return t.category or (t.merchant.category if t.merchant else None) or "uncategorised"


# ----------------------------------------------------------------------------- presentation


def tx_summary(t: Transaction, tz: ZoneInfo) -> dict:
    """Compact transaction shape returned by list/search tools."""
    out = {
        "id": t.id,
        "date": t.created.astimezone(tz).date().isoformat(),
        "time": t.created.astimezone(tz).strftime("%H:%M"),
        "amount": t.amount.to_dict(),
        "direction": t.direction,
        "name": t.display_name,
        "category": category_of(t),
        "status": "declined" if t.declined else ("settled" if t.settled else "pending"),
    }
    if t.local_amount.currency != t.amount.currency:
        out["local_amount"] = t.local_amount.to_dict()
    if t.is_internal_transfer:
        out["internal_transfer"] = True
    if t.notes:
        out["notes"] = t.notes
    return out


def tx_detail(t: Transaction, tz: ZoneInfo) -> dict:
    out = tx_summary(t, tz)
    out.update(
        {
            "account_id": t.account_id,
            "timestamp": t.created.isoformat(),
            "settled_at": t.settled.isoformat() if t.settled else None,
            "description": t.description,
            "local_amount": t.local_amount.to_dict(),
            "merchant": None
            if t.merchant is None
            else {
                k: v
                for k, v in {
                    "id": t.merchant.id,
                    "name": t.merchant.name,
                    "category": t.merchant.category,
                    "address": t.merchant.address,
                    "online": t.merchant.online,
                    "website": t.merchant.website,
                    "emoji": t.merchant.emoji,
                }.items()
                if v not in (None, "")
            },
            "counterparty": t.counterparty_name,
            "decline_reason": t.decline_reason,
            "is_top_up": t.is_top_up,
            "internal_transfer": t.is_internal_transfer,
            "pot_id": t.pot_id,
            "payment_scheme": t.scheme,
            "category_splits": {k: Money(v, t.amount.currency).to_dict() for k, v in t.categories.items()},
            "tags": list(t.tags),
            "metadata": t.metadata,
        }
    )
    return {k: v for k, v in out.items() if v not in (None, [], {})}


# ----------------------------------------------------------------------------- filtering and search


@dataclass
class Filter:
    query: str | None = None
    min_amount: int | None = None  # minor units, compared to absolute amount
    max_amount: int | None = None
    direction: str | None = None  # "debit" | "credit"
    category: str | None = None
    include_declined: bool = False
    include_internal: bool = True


def _haystack(t: Transaction) -> str:
    parts = [t.display_name, t.description, t.counterparty_name, t.notes, category_of(t)]
    if t.merchant:
        parts += [t.merchant.name, t.merchant.website, t.merchant.address]
    parts += list(t.metadata.values())
    return " " + _norm(" ".join(p for p in parts if p)) + " "


def matches(t: Transaction, f: Filter) -> bool:
    if t.declined and not f.include_declined:
        return False
    if t.is_internal_transfer and not f.include_internal:
        return False
    if f.direction and t.direction != f.direction:
        return False
    a = abs(t.amount.minor)
    if f.min_amount is not None and a < f.min_amount:
        return False
    if f.max_amount is not None and a > f.max_amount:
        return False
    if f.category and _norm(category_of(t)) != _norm(f.category):
        return False
    if f.query:
        hay = _haystack(t)
        squashed = hay.replace(" ", "")
        for term in _norm(f.query).split():
            # Word-prefix match, or substring match on the squashed text ("jlc" finds "JLCPCB",
            # "amazon" finds "AMZNMktplace amazon.co.uk").
            if f" {term}" not in hay and term not in squashed:
                return False
    return True


def search(txs: Iterable[Transaction], f: Filter) -> list[Transaction]:
    return [t for t in txs if matches(t, f)]


# ----------------------------------------------------------------------------- aggregation


@dataclass
class _Bucket:
    name: str
    currency: str
    spent: int = 0
    refunded: int = 0
    count: int = 0
    first: datetime | None = None
    last: datetime | None = None
    example_ids: list[str] = field(default_factory=list)

    def add(self, t: Transaction) -> None:
        if t.amount.minor < 0:
            self.spent += -t.amount.minor
            self.count += 1
        else:
            self.refunded += t.amount.minor
        self.first = min(self.first, t.created) if self.first else t.created
        self.last = max(self.last, t.created) if self.last else t.created
        if len(self.example_ids) < 3:
            self.example_ids.append(t.id)

    def to_dict(self, tz: ZoneInfo) -> dict:
        return {
            "name": self.name,
            "spent": Money(self.spent, self.currency).to_dict(),
            "refunded": Money(self.refunded, self.currency).to_dict(),
            "net_spent": Money(self.spent - self.refunded, self.currency).to_dict(),
            "transactions": self.count,
            "first_date": self.first.astimezone(tz).date().isoformat() if self.first else None,
            "last_date": self.last.astimezone(tz).date().isoformat() if self.last else None,
            "example_transaction_ids": self.example_ids,
        }


def _spend_or_refund(t: Transaction) -> bool:
    # Refunds are credits from a merchant: not top-ups, not internal, not declined.
    if t.declined or t.is_internal_transfer:
        return False
    return t.amount.minor < 0 or (t.merchant is not None and not t.is_top_up)


def by_merchant(txs: Iterable[Transaction], tz: ZoneInfo, limit: int = 25) -> dict:
    buckets: dict[str, _Bucket] = {}
    for t in txs:
        if not _spend_or_refund(t):
            continue
        k = merchant_key(t)
        b = buckets.get(k)
        if b is None:
            b = buckets[k] = _Bucket(t.display_name, t.amount.currency)
        b.add(t)
    ranked = sorted(buckets.values(), key=lambda b: b.spent - b.refunded, reverse=True)
    return _ranked(ranked, tz, limit)


def by_category(txs: Iterable[Transaction], tz: ZoneInfo) -> dict:
    buckets: dict[str, _Bucket] = {}
    for t in txs:
        if not _spend_or_refund(t):
            continue
        splits = t.categories if t.categories and t.amount.minor < 0 else {category_of(t): t.amount.minor}
        for cat, amt in splits.items():
            b = buckets.get(cat)
            if b is None:
                b = buckets[cat] = _Bucket(cat, t.amount.currency)
            b.add(replace(t, amount=Money(amt, t.amount.currency)))
    ranked = sorted(buckets.values(), key=lambda b: b.spent - b.refunded, reverse=True)
    return _ranked(ranked, tz, limit=100)


def _ranked(ranked: list[_Bucket], tz: ZoneInfo, limit: int) -> dict:
    currency = ranked[0].currency if ranked else "GBP"
    total_spent = sum(b.spent for b in ranked)
    total_refunded = sum(b.refunded for b in ranked)
    return {
        "total_spent": Money(total_spent, currency).to_dict(),
        "total_refunded": Money(total_refunded, currency).to_dict(),
        "total_net_spent": Money(total_spent - total_refunded, currency).to_dict(),
        "groups": [b.to_dict(tz) for b in ranked[:limit]],
        "groups_total": len(ranked),
        "groups_omitted": max(0, len(ranked) - limit),
    }


def cashflow(txs: Iterable[Transaction]) -> dict:
    money_in = money_out = to_pots = from_pots = 0
    n_in = n_out = 0
    currency = "GBP"
    for t in txs:
        currency = t.amount.currency
        if t.declined:
            continue
        if t.is_internal_transfer:
            if t.amount.minor < 0:
                to_pots += -t.amount.minor
            else:
                from_pots += t.amount.minor
        elif t.amount.minor < 0:
            money_out += -t.amount.minor
            n_out += 1
        else:
            money_in += t.amount.minor
            n_in += 1
    return {
        "money_in": Money(money_in, currency).to_dict(),
        "money_out": Money(money_out, currency).to_dict(),
        "net": Money(money_in - money_out, currency).to_dict(),
        "transactions_in": n_in,
        "transactions_out": n_out,
        "moved_into_pots": Money(to_pots, currency).to_dict(),
        "moved_out_of_pots": Money(from_pots, currency).to_dict(),
    }


def largest(txs: Iterable[Transaction], direction: str = "debit", limit: int = 10) -> list[Transaction]:
    pool = [
        t
        for t in txs
        if not t.declined and not t.is_internal_transfer and t.direction == direction and t.amount.minor != 0
    ]
    return sorted(pool, key=lambda t: abs(t.amount.minor), reverse=True)[:limit]


# ----------------------------------------------------------------------------- recurring payments

_CADENCES = (
    ("weekly", 7, 5, 9),
    ("fortnightly", 14, 12, 17),
    ("monthly", 30.44, 25, 36),
    ("quarterly", 91.3, 80, 100),
    ("yearly", 365.25, 340, 390),
)


def _cadence(median_gap: float) -> tuple[str, float] | None:
    for name, days, lo, hi in _CADENCES:
        if lo <= median_gap <= hi:
            return name, days
    return None


def recurring(txs: Iterable[Transaction], tz: ZoneInfo, today: date) -> dict:
    """Best-effort detection of repeating outgoing payments (subscriptions, bills, standing orders).

    A merchant counts as recurring when it has at least 3 payments (2 for yearly) whose gaps cluster around a
    known cadence and whose amounts are reasonably stable. Active = last payment no later than 1.5 cadences ago.
    """
    groups: dict[str, list[Transaction]] = defaultdict(list)
    for t in txs:
        if t.counts_as_spending:
            groups[merchant_key(t)].append(t)

    found = []
    for items in groups.values():
        items.sort(key=lambda t: t.created)
        # Collapse same-day duplicates (e.g. a pre-auth and its charge).
        days: list[Transaction] = []
        for t in items:
            if days and days[-1].created.astimezone(tz).date() == t.created.astimezone(tz).date():
                continue
            days.append(t)
        if len(days) < 2:
            continue
        gaps = [(b.created - a.created).total_seconds() / 86400 for a, b in zip(days, days[1:], strict=False)]
        med = statistics.median(gaps)
        cad = _cadence(med)
        if cad is None:
            continue
        name, cad_days = cad
        if len(days) < (2 if name == "yearly" else 3):
            continue
        # Gaps must mostly agree with the cadence.
        lo, hi = next((lo, hi) for n, _, lo, hi in _CADENCES if n == name)
        on_beat = sum(1 for g in gaps if lo <= g <= hi) / len(gaps)
        if on_beat < 0.6:
            continue
        amounts = [-t.amount.minor for t in days]
        recent = amounts[-6:]
        typical = int(statistics.median(recent))
        spread = (max(recent) - min(recent)) / typical if typical else 1.0
        last = days[-1].created.astimezone(tz).date()
        next_due = last + timedelta(days=round(cad_days))
        active = (today - last).days <= cad_days * 1.5
        currency = days[-1].amount.currency
        monthly = round(typical * 30.44 / cad_days)
        found.append(
            {
                "name": days[-1].display_name,
                "category": category_of(days[-1]),
                "cadence": name,
                "typical_amount": Money(typical, currency).to_dict(),
                "amount_varies": spread > 0.1,
                "estimated_monthly_cost": Money(monthly, currency).to_dict(),
                "payments_seen": len(days),
                "first_seen": days[0].created.astimezone(tz).date().isoformat(),
                "last_paid": last.isoformat(),
                "next_expected": next_due.isoformat() if active else None,
                "active": active,
                "confidence": "high" if on_beat >= 0.9 and spread <= 0.1 and len(days) >= 4 else "medium",
                "last_transaction_id": days[-1].id,
            }
        )
    found.sort(key=lambda r: (not r["active"], -r["estimated_monthly_cost"]["minor_units"]))
    active = [r for r in found if r["active"]]
    currency = active[0]["typical_amount"]["currency"] if active else "GBP"
    return {
        "active_estimated_monthly_total": Money(
            sum(r["estimated_monthly_cost"]["minor_units"] for r in active), currency
        ).to_dict(),
        "active_count": len(active),
        "recurring": found,
    }
