"""Demo bank: deterministic, fictional Monzo-shaped data.

Used for screenshots and videos (never show real finances), for trying Grokzo without a Monzo account, and in
tests. Payloads are Monzo-JSON-shaped and go through the real mapper, so the demo exercises the same code path.
Every name and number here is invented.
"""

from __future__ import annotations

import random
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from grokzo.bank import models
from grokzo.bank.provider import BankError
from grokzo.monzo import mapper

ACCOUNT_ID = "acc_demo000000000000000001"
JOINT_ID = "acc_demo000000000000000002"

_MERCHANTS = {
    "tesco": ("merch_demo_tesco", "Tesco", "groceries", "🛒"),
    "sainsburys": ("merch_demo_sains", "Sainsbury's", "groceries", "🛒"),
    "pret": ("merch_demo_pret", "Pret A Manger", "eating_out", "☕"),
    "amazon": ("merch_demo_amzn", "Amazon", "shopping", "📦"),
    "tfl": ("merch_demo_tfl", "Transport for London", "transport", "🚇"),
    "netflix": ("merch_demo_nflx", "Netflix", "entertainment", "🎬"),
    "spotify": ("merch_demo_spot", "Spotify", "entertainment", "🎵"),
    "icloud": ("merch_demo_appl", "Apple", "bills", "☁️"),
    "jlcpcb": ("merch_demo_jlc", "JLCPCB", "shopping", "🔧"),
    "gym": ("merch_demo_gym", "PureGym", "personal_care", "🏋️"),
    "dishoom": ("merch_demo_dish", "Dishoom", "eating_out", "🍛"),
    "octopus": ("merch_demo_octo", "Octopus Energy", "bills", "💡"),
    "trainline": ("merch_demo_train", "Trainline", "transport", "🚆"),
    "github": ("merch_demo_gh", "GitHub", "bills", "💻"),
}


class DemoProvider:
    name = "demo"

    def __init__(self, today: date | None = None, seed: int = 7) -> None:
        self.today = today or datetime.now(UTC).date()
        self._raw = _generate(self.today, seed)
        self._by_id = {r["id"]: r for r in self._raw}

    async def accounts(self) -> list[models.Account]:
        start = (self.today - timedelta(days=500)).isoformat() + "T09:00:00Z"
        return [
            mapper.account(
                {
                    "id": ACCOUNT_ID,
                    "description": "user_demo",
                    "type": "uk_retail",
                    "currency": "GBP",
                    "created": start,
                    "closed": False,
                    "owners": [{"preferred_name": "Demo User"}],
                    "account_number": "12345678",
                    "sort_code": "040004",
                }
            ),
            mapper.account(
                {
                    "id": JOINT_ID,
                    "description": "Joint account",
                    "type": "uk_retail_joint",
                    "currency": "GBP",
                    "created": start,
                    "closed": False,
                    "owners": [{"preferred_name": "Demo User"}, {"preferred_name": "Demo Partner"}],
                }
            ),
        ]

    async def balance(self, account_id: str) -> models.Balance:
        if account_id == ACCOUNT_ID:
            d = {
                "balance": 184_233,
                "total_balance": 184_233 + 612_500 + 95_000,
                "currency": "GBP",
                "spend_today": -1_240,
            }
        elif account_id == JOINT_ID:
            d = {"balance": 52_310, "total_balance": 52_310, "currency": "GBP", "spend_today": 0}
        else:
            raise BankError("Not found at Monzo.")
        return mapper.balance(account_id, d, datetime.now(UTC))

    async def pots(self, account_id: str) -> list[models.Pot]:
        if account_id != ACCOUNT_ID:
            return []
        created = (self.today - timedelta(days=400)).isoformat() + "T10:00:00Z"
        raw = [
            {
                "id": "pot_demo_rainy",
                "name": "Rainy day",
                "balance": 612_500,
                "currency": "GBP",
                "type": "flexible_savings",
                "goal_amount": 1_000_000,
                "created": created,
                "deleted": False,
            },
            {
                "id": "pot_demo_bills",
                "name": "Bills",
                "balance": 95_000,
                "currency": "GBP",
                "type": "default",
                "created": created,
                "deleted": False,
            },
            {
                "id": "pot_demo_old",
                "name": "Old holiday",
                "balance": 0,
                "currency": "GBP",
                "created": created,
                "deleted": True,
            },
        ]
        return [mapper.pot(account_id, p) for p in raw]

    async def transaction(self, transaction_id: str) -> models.Transaction:
        r = self._by_id.get(transaction_id)
        if r is None:
            raise BankError("Not found at Monzo.")
        return mapper.transaction(r)

    async def transactions_raw(
        self, account_id: str, since: datetime | str | None = None, before: datetime | None = None
    ) -> AsyncIterator[tuple[models.Transaction, dict[str, Any]]]:
        for r in self._raw:
            if r["account_id"] != account_id:
                continue
            t = mapper.transaction(r)
            if isinstance(since, datetime) and t.created < since:
                continue
            if before and t.created >= before:
                continue
            yield t, r

    async def transactions(self, account_id, since=None, before=None):  # noqa: ANN001
        async for t, _ in self.transactions_raw(account_id, since, before):
            yield t


def _generate(today: date, seed: int) -> list[dict[str, Any]]:
    rng = random.Random(seed)  # noqa: S311 - fake data, not security
    out: list[dict[str, Any]] = []
    n = 0

    def tx(
        day: date,
        amount: int,
        merchant: str | None = None,
        *,
        hour: int = 12,
        desc: str | None = None,
        category: str | None = None,
        account: str = ACCOUNT_ID,
        **extra: Any,
    ) -> None:
        nonlocal n
        if day > today:
            return
        n += 1
        created = datetime.combine(day, time(hour, rng.randint(0, 59), rng.randint(0, 59)), tzinfo=UTC)
        m = None
        if merchant:
            mid, name, cat, emoji = _MERCHANTS[merchant]
            m = {
                "id": mid,
                "group_id": mid.replace("merch", "grp"),
                "name": name,
                "category": cat,
                "emoji": emoji,
                "logo": "",
                "address": {"city": "London", "country": "GBR"},
                "online": merchant in ("amazon", "netflix", "spotify", "icloud", "jlcpcb", "github", "trainline"),
            }
        settled = "" if (today - day).days < 1 else (created + timedelta(days=1)).isoformat().replace("+00:00", "Z")
        out.append(
            {
                "id": f"tx_demo{n:08d}",
                "account_id": account,
                "amount": amount,
                "currency": "GBP",
                "local_amount": extra.pop("local_amount", amount),
                "local_currency": extra.pop("local_currency", "GBP"),
                "created": created.isoformat().replace("+00:00", "Z"),
                "settled": settled,
                "description": desc or (m["name"].upper() if m else "TRANSFER"),
                "category": category or (m["category"] if m else "general"),
                "merchant": m,
                "notes": extra.pop("notes", ""),
                "metadata": extra.pop("metadata", {}),
                "is_load": extra.pop("is_load", False),
                "scheme": extra.pop("scheme", "mastercard" if m else "payport_faster_payments"),
                "counterparty": extra.pop("counterparty", {}),
                **extra,
            }
        )

    start = today - timedelta(days=430)
    d = start
    while d <= today:
        dom, dow = d.day, d.weekday()
        if dom == 25:
            tx(
                d,
                385_000,
                desc="ACME ENGINEERING LTD SALARY",
                category="income",
                hour=6,
                counterparty={"name": "Acme Engineering Ltd"},
                scheme="bacs",
            )
            tx(
                d,
                -50_000,
                desc="pot_demo_rainy",
                category="savings",
                hour=7,
                metadata={"pot_id": "pot_demo_rainy"},
                scheme="uk_retail_pot",
            )
        if dom == 1:
            tx(
                d,
                -145_000,
                desc="RENT",
                category="bills",
                hour=8,
                counterparty={"name": "Landlord Lettings Ltd"},
                scheme="payport_faster_payments",
            )
            tx(d, -40_000, account=JOINT_ID, desc="Household", category="transfers", hour=8)
        if dom == 3:
            tx(d, -1_899, "netflix", hour=4)
        if dom == 9:
            tx(d, -1_199, "spotify", hour=4)
        if dom == 14:
            tx(d, -299, "icloud", hour=4)
            tx(d, -3_499, "gym", hour=5)
        if dom == 18:
            tx(d, -rng.randint(9_000, 14_000), "octopus", hour=9)
        if dom == 5 and d.month in (1, 4, 7, 10):
            tx(d, -400, "github", hour=3)
        if dow in (2, 5):
            tx(d, -rng.randint(2_500, 9_500), rng.choice(["tesco", "sainsburys"]), hour=18)
        if dow < 5 and rng.random() < 0.55:
            tx(d, -rng.choice([385, 420, 495, 650]), "pret", hour=8)
        if dow < 5 and rng.random() < 0.7:
            tx(d, -rng.choice([280, 290, 560, 880]), "tfl", hour=19, desc="TFL TRAVEL CH")
        if rng.random() < 0.12:
            tx(d, -rng.randint(899, 8_999), "amazon", hour=21)
        if rng.random() < 0.05:
            tx(d, -rng.randint(4_500, 9_800), "dishoom", hour=20)
        if rng.random() < 0.02:
            tx(d, -rng.randint(3_000, 12_000), "trainline", hour=10)
        if dom == 11 and d.month % 2 == 0:
            tx(
                d,
                -rng.randint(2_100, 18_700),
                "jlcpcb",
                hour=15,
                local_amount=-rng.randint(2_500, 22_000),
                local_currency="USD",
            )
        d += timedelta(days=1)

    # A few memorable one-offs.
    tx(today - timedelta(days=20), -24_999, "amazon", hour=22, notes="Bench power supply #lab")
    tx(today - timedelta(days=17), 24_999, "amazon", hour=10, desc="AMAZON REFUND")
    tx(today - timedelta(days=9), -12_000, "dishoom", hour=21, decline_reason="INSUFFICIENT_FUNDS")
    tx(today - timedelta(days=40), 20_000, desc="Top up", category="mondo", is_load=True, hour=9)
    tx(today - timedelta(days=1), -1_240, "pret", hour=8)
    tx(today - timedelta(days=1), -6_830, "tesco", hour=18)
    tx(today - timedelta(days=1), -2_350, "trainline", hour=7)
    out.sort(key=lambda r: (r["created"], r["id"]))
    return out
