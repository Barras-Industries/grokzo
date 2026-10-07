"""Monzo JSON -> bank-neutral models. Lenient: undocumented fields are optional."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from grokzo.bank.models import Account, Balance, Merchant, Pot, Transaction
from grokzo.money import Money


def parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    # Monzo uses RFC 3339 with Z and variable fractional digits.
    v = value.replace("Z", "+00:00")
    if "." in v:
        head, rest = v.split(".", 1)
        frac = ""
        i = 0
        while i < len(rest) and rest[i].isdigit():
            frac += rest[i]
            i += 1
        v = f"{head}.{(frac + '000000')[:6]}{rest[i:]}"
    dt = datetime.fromisoformat(v)
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def account(d: dict[str, Any]) -> Account:
    owners = tuple(o.get("preferred_name") or "" for o in d.get("owners") or [] if isinstance(o, dict))
    number = d.get("account_number") or ""
    return Account(
        id=d["id"],
        provider="monzo",
        type=d.get("type") or "unknown",
        description=d.get("description") or "",
        currency=d.get("currency") or "GBP",
        created=parse_ts(d.get("created")) or datetime.fromtimestamp(0, UTC),
        closed=bool(d.get("closed", False)),
        owners=tuple(o for o in owners if o),
        sort_code=d.get("sort_code"),
        account_number_last4=number[-4:] if number else None,
    )


def balance(account_id: str, d: dict[str, Any], now: datetime) -> Balance:
    cur = d.get("currency") or "GBP"
    return Balance(
        account_id=account_id,
        balance=Money(int(d.get("balance", 0)), cur),
        total_balance=Money(int(d.get("total_balance", d.get("balance", 0))), cur),
        spend_today=Money(int(d["spend_today"]), cur) if d.get("spend_today") is not None else None,
        as_of=now,
    )


def pot(account_id: str, d: dict[str, Any]) -> Pot:
    cur = d.get("currency") or "GBP"
    goal = d.get("goal_amount")
    return Pot(
        id=d["id"],
        account_id=d.get("current_account_id") or account_id,
        name=d.get("name") or "Pot",
        balance=Money(int(d.get("balance", 0)), cur),
        type=d.get("type") or d.get("style"),
        goal=Money(int(goal), cur) if isinstance(goal, int) and goal > 0 else None,
        created=parse_ts(d.get("created")) or datetime.fromtimestamp(0, UTC),
        updated=parse_ts(d.get("updated")),
        deleted=bool(d.get("deleted", False)),
        locked=bool(d.get("locked", False)),
    )


def _merchant(m: Any) -> Merchant | None:
    if not isinstance(m, dict) or not m.get("name"):
        return None
    addr = m.get("address") or {}
    addr_str = ", ".join(x for x in (addr.get("short_formatted") or addr.get("address"), addr.get("city")) if x)
    return Merchant(
        id=m.get("id"),
        name=m["name"],
        category=m.get("category"),
        logo=m.get("logo") or None,
        emoji=m.get("emoji") or None,
        address=addr_str or None,
        online=m.get("online"),
        website=(m.get("metadata") or {}).get("website") or None,
    )


def _is_pot_transfer(d: dict[str, Any]) -> tuple[bool, str | None]:
    md = d.get("metadata") or {}
    pot_id = md.get("pot_id")
    desc = d.get("description") or ""
    if pot_id or d.get("scheme") == "uk_retail_pot" or desc.startswith("pot_"):
        return True, pot_id or (desc if desc.startswith("pot_") else None)
    return False, None


def transaction(d: dict[str, Any]) -> Transaction:
    cur = d.get("currency") or "GBP"
    amount = Money(int(d.get("amount", 0)), cur)
    local_cur = d.get("local_currency") or cur
    local_amount = Money(int(d.get("local_amount", d.get("amount", 0))), local_cur)
    internal, pot_id = _is_pot_transfer(d)
    cp = d.get("counterparty") or {}
    md = {str(k): str(v) for k, v in (d.get("metadata") or {}).items() if isinstance(v, str | int | float | bool)}
    cats = {str(k): int(v) for k, v in (d.get("categories") or {}).items() if isinstance(v, int)}
    tags = tuple(t for t in (d.get("notes") or "").split() if t.startswith("#"))
    return Transaction(
        id=d["id"],
        account_id=d.get("account_id") or "",
        amount=amount,
        local_amount=local_amount,
        created=parse_ts(d.get("created")) or datetime.fromtimestamp(0, UTC),
        settled=parse_ts(d.get("settled")),
        description=d.get("description") or "",
        category=d.get("category"),
        merchant=_merchant(d.get("merchant")),
        counterparty_name=cp.get("name") or cp.get("preferred_name") or None,
        notes=d.get("notes") or None,
        declined=bool(d.get("decline_reason")),
        decline_reason=d.get("decline_reason") or None,
        is_internal_transfer=internal,
        is_top_up=bool(d.get("is_load", False)),
        scheme=d.get("scheme"),
        pot_id=pot_id,
        categories=cats,
        tags=tags,
        metadata=md,
    )
