"""Demo bank: deterministic, fictional Monzo-shaped data.

Used for screenshots and videos (never show real finances), for trying Grokzo without a Monzo account, and in
tests. Payloads are Monzo-JSON-shaped and go through the real mapper, so the demo exercises the same code path.
Every name and number here is invented.
"""

from __future__ import annotations

import random
import re
from collections.abc import AsyncIterator, Callable, Iterator
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from grokzo.bank import models
from grokzo.bank.provider import BankError
from grokzo.monzo import mapper
from grokzo.storage.db import Database

ACCOUNT_ID = "acc_demo000000000000000001"
JOINT_ID = "acc_demo000000000000000002"
LONDON = ZoneInfo("Europe/London")
HISTORY_DAYS = 430
_ID = re.compile(r"tx_demo(\d{4})(\d{2})(\d{2})\d{2}")
_ONE_OFF_CYCLE = 42
_ONE_OFF_EPOCH = date(2026, 9, 16).toordinal()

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
    """Invented bank whose history always runs up to the current date (Europe/London).

    Each day's transactions depend only on the seed and that date, so the history for a given date is always the
    same, ids (`tx_demoYYYYMMDDNN`) never change once a day exists, and a long-running server keeps gaining new
    days. Pass `today` to pin the date (whole day visible) or `clock` to drive time from a test.
    """

    name = "demo"

    def __init__(self, today: date | None = None, seed: int = 7, clock: Callable[[], datetime] | None = None) -> None:
        if clock is None:
            if today is not None:
                pinned = datetime.combine(today, time(23, 59, 59), tzinfo=LONDON)
                clock = lambda: pinned  # noqa: E731
            else:
                clock = lambda: datetime.now(UTC)  # noqa: E731
        self._clock = clock
        self._seed = seed
        self._days: dict[date, list[dict[str, Any]]] = {}

    def _now(self) -> datetime:
        return self._clock().astimezone(UTC)

    @property
    def today(self) -> date:
        return self._now().astimezone(LONDON).date()

    def _day(self, day: date) -> list[dict[str, Any]]:
        if day not in self._days:
            self._days[day] = _generate_day(day, self._seed)
        return self._days[day]

    def _visible(self) -> Iterator[dict[str, Any]]:
        """Every transaction from the history window up to now, settled status as of now."""
        now = self._now()
        today = now.astimezone(LONDON).date()
        first = today - timedelta(days=HISTORY_DAYS)
        for d in [d for d in self._days if d < first]:
            del self._days[d]
        day = first
        while day <= today:
            for r in self._day(day):
                if _created(r) <= now:
                    yield _as_of(r, now)
            day += timedelta(days=1)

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
        m = _ID.fullmatch(transaction_id)
        now = self._now()
        if m:
            try:
                day = date(int(m[1]), int(m[2]), int(m[3]))
            except ValueError:
                day = None
            for r in self._day(day) if day else []:
                if r["id"] == transaction_id and _created(r) <= now:
                    return mapper.transaction(_as_of(r, now))
        raise BankError("Not found at Monzo.")

    async def transactions_raw(
        self, account_id: str, since: datetime | str | None = None, before: datetime | None = None
    ) -> AsyncIterator[tuple[models.Transaction, dict[str, Any]]]:
        for r in self._visible():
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


def forget_old_demo_ids(db: Database) -> int:
    """Drop demo rows stored by older versions, whose ids counted from the server's start date and so would sit
    beside today's date-based ids as a second, overlapping history. Only ever touches provider='demo' rows."""
    with db.tx() as c:
        return c.execute(
            "DELETE FROM transactions WHERE provider = 'demo' AND id NOT GLOB ?", ("tx_demo" + "[0-9]" * 10,)
        ).rowcount


def _created(r: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(r["created"])


def _as_of(r: dict[str, Any], now: datetime) -> dict[str, Any]:
    """The record as the bank would show it at `now`: card payments settle a day after they were made."""
    settles = _created(r) + timedelta(days=1)
    return {**r, "settled": "" if settles > now else settles.isoformat().replace("+00:00", "Z")}


def _generate_day(day: date, seed: int) -> list[dict[str, Any]]:
    """One day's transactions, a pure function of the seed and the date (`settled` is filled in by `_as_of`)."""
    rng = random.Random(f"grokzo-demo:{seed}:{day.isoformat()}")  # noqa: S311 - fake data, not security
    out: list[dict[str, Any]] = []

    def tx(
        amount: int,
        merchant: str | None = None,
        *,
        hour: int = 12,
        desc: str | None = None,
        category: str | None = None,
        account: str = ACCOUNT_ID,
        **extra: Any,
    ) -> None:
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
        out.append(
            {
                "id": f"tx_demo{day:%Y%m%d}{len(out) + 1:02d}",
                "account_id": account,
                "amount": amount,
                "currency": "GBP",
                "local_amount": extra.pop("local_amount", amount),
                "local_currency": extra.pop("local_currency", "GBP"),
                "created": created.isoformat().replace("+00:00", "Z"),
                "settled": "",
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

    dom, dow = day.day, day.weekday()
    if dom == 25:
        tx(
            385_000,
            desc="ACME ENGINEERING LTD SALARY",
            category="income",
            hour=6,
            counterparty={"name": "Acme Engineering Ltd"},
            scheme="bacs",
        )
        tx(
            -50_000,
            desc="pot_demo_rainy",
            category="savings",
            hour=7,
            metadata={"pot_id": "pot_demo_rainy"},
            scheme="uk_retail_pot",
        )
    if dom == 1:
        tx(
            -145_000,
            desc="RENT",
            category="bills",
            hour=8,
            counterparty={"name": "Landlord Lettings Ltd"},
            scheme="payport_faster_payments",
        )
        tx(-40_000, account=JOINT_ID, desc="Household", category="transfers", hour=8)
    if dom == 3:
        tx(-1_899, "netflix", hour=4)
    if dom == 9:
        tx(-1_199, "spotify", hour=4)
    if dom == 14:
        tx(-299, "icloud", hour=4)
        tx(-3_499, "gym", hour=5)
    if dom == 18:
        tx(-rng.randint(9_000, 14_000), "octopus", hour=9)
    if dom == 5 and day.month in (1, 4, 7, 10):
        tx(-400, "github", hour=3)
    # Every day has a coffee, a train ticket and a shop, so "what did I spend yesterday?" always has an answer.
    tx(-rng.choice([385, 420, 495, 650, 1_240]), "pret", hour=8)
    tx(-rng.choice([590, 1_120, 1_480, 2_350]), "trainline", hour=7)
    if dow in (2, 5):
        tx(-rng.randint(2_500, 9_500), rng.choice(["tesco", "sainsburys"]), hour=18)
    tx(-rng.randint(350, 6_830), "tesco", hour=17)
    if dow < 5 and rng.random() < 0.7:
        tx(-rng.choice([280, 290, 560, 880]), "tfl", hour=19, desc="TFL TRAVEL CH")
    if rng.random() < 0.12:
        tx(-rng.randint(899, 8_999), "amazon", hour=21)
    if rng.random() < 0.05:
        tx(-rng.randint(4_500, 9_800), "dishoom", hour=20)
    if dom == 11 and day.month % 2 == 0:
        tx(
            -rng.randint(2_100, 18_700),
            "jlcpcb",
            hour=15,
            local_amount=-rng.randint(2_500, 22_000),
            local_currency="USD",
        )

    # A few memorable one-offs, repeating every few weeks so recent history always has them.
    beat = (day.toordinal() - _ONE_OFF_EPOCH) % _ONE_OFF_CYCLE
    if beat == 0:
        tx(-24_999, "amazon", hour=22, notes="Bench power supply #lab")
    if beat == 3:
        tx(24_999, "amazon", hour=10, desc="AMAZON REFUND")
    if beat == 11:
        tx(-12_000, "dishoom", hour=21, decline_reason="INSUFFICIENT_FUNDS")
    if beat == 20:
        tx(20_000, desc="Top up", category="mondo", is_load=True, hour=9)
    out.sort(key=lambda r: (r["created"], r["id"]))
    return out
