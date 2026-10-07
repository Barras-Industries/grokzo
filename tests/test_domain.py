"""Money, Monzo parsing/normalisation, periods, search and aggregation."""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from grokzo.demo import DemoProvider
from grokzo.money import Money, parse_major
from grokzo.monzo import mapper
from grokzo.transactions import analytics as an
from grokzo.transactions import periods

LON = ZoneInfo("Europe/London")

# ------------------------------------------------------------------ money


def test_money_formats_exactly():
    assert Money(-1234, "GBP").decimal_str() == "-12.34"
    assert Money(5, "GBP").display() == "£0.05"
    assert Money(123456789, "GBP").display() == "£1,234,567.89"
    assert Money(-500, "JPY").display() == "-500 JPY"
    assert Money(1000, "SEK").display() == "10.00 SEK"
    assert Money(-1, "GBP").to_dict() == {"minor_units": -1, "value": "-0.01", "currency": "GBP", "display": "-£0.01"}


def test_money_sums_are_exact():
    # 0.1 + 0.2 in floats is 0.30000000000000004; in minor units it is 30.
    total = Money(10, "GBP") + Money(20, "GBP")
    assert total.minor == 30 and total.decimal_str() == "0.30"
    assert sum((Money(1, "GBP") for _ in range(1000)), Money(0, "GBP")).decimal_str() == "10.00"


def test_money_rejects_floats_and_mixed_currencies():
    with pytest.raises(TypeError):
        Money(1.5, "GBP")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        Money(1, "GBP") + Money(1, "EUR")


@pytest.mark.parametrize(
    ("raw", "minor"), [("100", 10000), (100, 10000), ("12.5", 1250), ("£1,000.01", 100001), (0.1, 10)]
)
def test_parse_major(raw, minor):
    assert parse_major(raw).minor == minor


@pytest.mark.parametrize("raw", ["abc", "1.001", "nan", "inf", ""])
def test_parse_major_rejects(raw):
    with pytest.raises(ValueError):
        parse_major(raw)


# ------------------------------------------------------------------ Monzo parsing

DOC_TX = {  # shape from docs.monzo.com "List transactions", plus fields seen in practice
    "account_balance": 13013,
    "amount": -510,
    "created": "2015-08-22T12:20:18Z",
    "currency": "GBP",
    "description": "THE DE BEAUVOIR DELI C LONDON        GBR",
    "id": "tx_00008zIcpb1TB4yeIFXMzx",
    "merchant": {
        "address": {"address": "98 Southgate Road", "city": "London", "country": "GB", "postcode": "N1 3JD"},
        "created": "2015-08-22T12:20:18Z",
        "group_id": "grp_00008zIcpbBOaAr7TTP3sv",
        "id": "merch_00008zIcpbAKe8shBxXUtl",
        "logo": "https://pbs.twimg.com/profile_images/527043602623389696/68_SgUWJ.jpeg",
        "emoji": "🍞",
        "name": "The De Beauvoir Deli Co.",
        "category": "eating_out",
    },
    "metadata": {},
    "notes": "Salmon sandwich 🍞 #lunch",
    "is_load": False,
    "settled": "2015-08-23T12:20:18Z",
    "category": "eating_out",
}


def test_parse_documented_transaction():
    t = mapper.transaction(DOC_TX)
    assert t.amount == Money(-510, "GBP") and t.direction == "debit"
    assert t.merchant.name == "The De Beauvoir Deli Co." and t.merchant.address == "98 Southgate Road, London"
    assert t.settled is not None and t.created == datetime(2015, 8, 22, 12, 20, 18, tzinfo=UTC)
    assert t.tags == ("#lunch",) and t.counts_as_spending and not t.is_internal_transfer


def test_parse_pending_declined_pot_foreign_and_unexpanded():
    pending = mapper.transaction({**DOC_TX, "settled": ""})
    assert pending.settled is None
    declined = mapper.transaction({**DOC_TX, "decline_reason": "INSUFFICIENT_FUNDS"})
    assert declined.declined and not declined.counts_as_spending
    pot = mapper.transaction(
        {**DOC_TX, "merchant": None, "description": "pot_0000X", "metadata": {"pot_id": "pot_0000X"}}
    )
    assert pot.is_internal_transfer and pot.pot_id == "pot_0000X" and not pot.counts_as_spending
    fx = mapper.transaction({**DOC_TX, "local_amount": -600, "local_currency": "EUR"})
    assert fx.local_amount == Money(-600, "EUR") and fx.amount == Money(-510, "GBP")
    unexpanded = mapper.transaction({**DOC_TX, "merchant": "merch_00008zIcpbAKe8shBxXUtl"})
    assert unexpanded.merchant is None and unexpanded.display_name.startswith("THE DE BEAUVOIR")
    nanos = mapper.transaction({**DOC_TX, "created": "2026-10-05T07:01:02.123456789Z"})
    assert nanos.created.microsecond == 123456


def test_parse_lenient_on_missing_fields():
    t = mapper.transaction({"id": "tx_1", "amount": 100})
    assert t.amount == Money(100, "GBP") and t.category is None and t.merchant is None


# ------------------------------------------------------------------ periods

NOW = datetime(2026, 10, 6, 9, 30, tzinfo=UTC)  # 10:30 BST


def test_yesterday_in_london_time():
    r = periods.resolve("yesterday", None, None, LON, now=NOW)
    assert r.start == datetime(2026, 10, 4, 23, 0, tzinfo=UTC)  # midnight BST
    assert r.end == datetime(2026, 10, 5, 23, 0, tzinfo=UTC)
    assert r.to_dict() == {"label": "yesterday", "from": "2026-10-05", "to": "2026-10-05", "timezone": "Europe/London"}


def test_last_month_across_year_and_dst():
    r = periods.resolve("last_month", None, None, LON, now=datetime(2026, 1, 15, tzinfo=UTC))
    assert r.to_dict()["from"] == "2025-12-01" and r.to_dict()["to"] == "2025-12-31"
    r = periods.resolve("last_month", None, None, LON, now=datetime(2026, 11, 2, tzinfo=UTC))
    assert r.start == datetime(2026, 9, 30, 23, 0, tzinfo=UTC)  # 1 Oct BST
    assert r.end == datetime(2026, 11, 1, 0, 0, tzinfo=UTC)  # 1 Nov GMT


def test_explicit_dates_are_inclusive_and_win():
    r = periods.resolve("today", "2026-09-01", "2026-09-30", LON, now=NOW)
    assert r.contains(datetime(2026, 9, 30, 22, 59, tzinfo=UTC))
    assert not r.contains(datetime(2026, 9, 30, 23, 0, tzinfo=UTC))
    r = periods.resolve(None, "2026-08", "2026-09", LON, now=NOW)
    assert r.to_dict()["to"] == "2026-09-30"


@pytest.mark.parametrize(
    ("p", "f", "t"), [("fortnight", None, None), (None, "2026-13-01", None), (None, "2026-09-10", "2026-09-01")]
)
def test_bad_periods(p, f, t):
    with pytest.raises(periods.PeriodError):
        periods.resolve(p, f, t, LON, now=NOW)


def test_week_starts_monday():
    r = periods.resolve("this_week", None, None, LON, now=NOW)  # Tue 6 Oct 2026
    assert r.to_dict()["from"] == "2026-10-05"


# ------------------------------------------------------------------ search and aggregation


@pytest.fixture(scope="module")
def demo_txs():
    import asyncio

    p = DemoProvider(today=date(2026, 10, 6))

    async def collect():
        out = []
        for acc in await p.accounts():
            out += [t async for t in p.transactions(acc.id)]
        return out

    txs = asyncio.run(collect())
    return sorted(txs, key=lambda t: t.created, reverse=True)


def test_search_is_fuzzy_enough(demo_txs):
    assert an.search(demo_txs, an.Filter(query="jlc"))[0].display_name == "JLCPCB"
    assert all(t.display_name == "Amazon" for t in an.search(demo_txs, an.Filter(query="AMAZON")))
    assert an.search(demo_txs, an.Filter(query="sainsbury"))
    assert not an.search(demo_txs, an.Filter(query="definitelynotamerchant"))


def test_search_amount_bounds_use_absolute_size(demo_txs):
    hits = an.search(demo_txs, an.Filter(min_amount=100_00))
    assert hits and all(abs(t.amount.minor) >= 100_00 for t in hits)
    out = an.search(demo_txs, an.Filter(min_amount=100_00, direction="debit"))
    assert all(t.amount.minor <= -100_00 for t in out)


def test_declined_excluded_by_default(demo_txs):
    assert not any(t.declined for t in an.search(demo_txs, an.Filter(query="dishoom")))
    assert any(t.declined for t in an.search(demo_txs, an.Filter(query="dishoom", include_declined=True)))


def test_merchant_aggregation_nets_refunds(demo_txs):
    oct_ = [t for t in demo_txs if t.created >= datetime(2026, 9, 1, tzinfo=UTC)]
    res = an.by_merchant(oct_, LON, limit=50)
    amazon = next(g for g in res["groups"] if g["name"] == "Amazon")
    assert amazon["refunded"]["minor_units"] == 24999
    assert amazon["net_spent"]["minor_units"] == amazon["spent"]["minor_units"] - 24999
    nets = [g["net_spent"]["minor_units"] for g in res["groups"]]
    assert nets == sorted(nets, reverse=True)
    assert all(g["name"] not in ("Top up",) for g in res["groups"])


def test_category_aggregation_and_splits(demo_txs):
    res = an.by_category(demo_txs[:200], LON)
    cats = {g["name"] for g in res["groups"]}
    assert "groceries" in cats and "savings" not in cats  # pot moves are not spending
    split = demo_txs[0].__class__(**{**{f: getattr(demo_txs[0], f) for f in demo_txs[0].__slots__}})
    from dataclasses import replace

    split = replace(demo_txs[0], amount=Money(-1000, "GBP"), categories={"groceries": -600, "shopping": -400})
    r = an.by_category([split], LON)
    assert {g["name"]: g["spent"]["minor_units"] for g in r["groups"]} == {"groceries": 600, "shopping": 400}


def test_cashflow_separates_pots(demo_txs):
    sept = [t for t in demo_txs if datetime(2026, 9, 1, tzinfo=UTC) <= t.created < datetime(2026, 10, 1, tzinfo=UTC)]
    cf = an.cashflow(sept)
    salary = 385_000
    refunds = sum(t.amount.minor for t in sept if t.counts_as_income and t.merchant is not None)
    assert cf["money_in"]["minor_units"] == salary + refunds  # salary plus merchant refunds, no pot moves
    assert cf["moved_into_pots"]["minor_units"] == 50_000
    assert cf["net"]["minor_units"] == cf["money_in"]["minor_units"] - cf["money_out"]["minor_units"]


def test_largest(demo_txs):
    top = an.largest(demo_txs, "debit", 3)
    assert top[0].amount.minor == -145_000  # rent
    assert not any(t.is_internal_transfer for t in top)


def test_recurring(demo_txs):
    res = an.recurring(demo_txs, LON, date(2026, 10, 6))
    by = {r["name"]: r for r in res["recurring"]}
    assert by["Netflix"]["cadence"] == "monthly" and by["Netflix"]["active"]
    assert by["GitHub"]["cadence"] == "quarterly"
    assert by["Octopus Energy"]["amount_varies"] is True
    assert "Tesco" not in by and "Pret A Manger" not in by
    assert res["active_estimated_monthly_total"]["minor_units"] > 0
