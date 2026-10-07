"""Serialise bank models to and from plain dicts (for SQLite and for tool output)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from grokzo.bank.models import Merchant, Transaction
from grokzo.money import Money


def _ts(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def transaction_to_record(t: Transaction) -> dict[str, Any]:
    return {
        "id": t.id,
        "account_id": t.account_id,
        "amount": t.amount.minor,
        "currency": t.amount.currency,
        "local_amount": t.local_amount.minor,
        "local_currency": t.local_amount.currency,
        "created": _ts(t.created),
        "settled": _ts(t.settled),
        "description": t.description,
        "category": t.category,
        "merchant": None
        if t.merchant is None
        else {
            "id": t.merchant.id,
            "name": t.merchant.name,
            "category": t.merchant.category,
            "logo": t.merchant.logo,
            "emoji": t.merchant.emoji,
            "address": t.merchant.address,
            "online": t.merchant.online,
            "website": t.merchant.website,
        },
        "counterparty_name": t.counterparty_name,
        "notes": t.notes,
        "declined": t.declined,
        "decline_reason": t.decline_reason,
        "is_internal_transfer": t.is_internal_transfer,
        "is_top_up": t.is_top_up,
        "scheme": t.scheme,
        "pot_id": t.pot_id,
        "categories": t.categories,
        "tags": list(t.tags),
        "metadata": t.metadata,
    }


def transaction_from_record(r: dict[str, Any]) -> Transaction:
    m = r.get("merchant")
    return Transaction(
        id=r["id"],
        account_id=r["account_id"],
        amount=Money(r["amount"], r["currency"]),
        local_amount=Money(r["local_amount"], r["local_currency"]),
        created=datetime.fromisoformat(r["created"]),
        settled=datetime.fromisoformat(r["settled"]) if r.get("settled") else None,
        description=r.get("description") or "",
        category=r.get("category"),
        merchant=Merchant(**m) if m else None,
        counterparty_name=r.get("counterparty_name"),
        notes=r.get("notes"),
        declined=bool(r.get("declined")),
        decline_reason=r.get("decline_reason"),
        is_internal_transfer=bool(r.get("is_internal_transfer")),
        is_top_up=bool(r.get("is_top_up")),
        scheme=r.get("scheme"),
        pot_id=r.get("pot_id"),
        categories=dict(r.get("categories") or {}),
        tags=tuple(r.get("tags") or ()),
        metadata=dict(r.get("metadata") or {}),
    )
