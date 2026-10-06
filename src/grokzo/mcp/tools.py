"""The MCP surface: read-only tools Grok calls to answer questions about the owner's bank account.

Every tool is annotated read-only/idempotent. Tool descriptions are written for the model: when to call the tool,
what the arguments mean, and how to read the result. Results are structured JSON; amounts are always an object
with exact `minor_units`, a decimal `value`, `currency` and a `display` string.
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from grokzo.bank.models import Account
from grokzo.bank.provider import BankAuthError, BankError
from grokzo.money import parse_major
from grokzo.server.state import AppState
from grokzo.transactions import analytics as an
from grokzo.transactions import periods

log = logging.getLogger("grokzo.mcp")

INSTRUCTIONS = """\
Grokzo gives read-only access to the user's own Monzo bank account (balances, pots and transactions).
It cannot move money, pay anyone, or change anything: there are no write tools.

Conventions:
- Every amount is an object: {minor_units, value, currency, display}. minor_units is exact (pence for GBP).
  Quote `display` to the user. Negative = money out (debit), positive = money in (credit).
- Dates are calendar dates in the user's timezone (shown in every result as `timezone`).
- Date arguments: pass `period` (today, yesterday, this_week, last_week, this_month, last_month, last_7_days,
  last_30_days, last_90_days, this_year, last_year, all_time) OR `from_date`/`to_date` as YYYY-MM-DD (inclusive).
  Prefer `period` for relative questions such as "yesterday" or "last month".
- "Spending" means money out excluding declined payments and moves into the user's own pots. Refunds are reported
  separately. Moves between the account and pots are internal transfers, never spending or income.
- Prefer the aggregation tools (spending_by_merchant, spending_by_category, monthly_cashflow,
  largest_transactions, recurring_payments) over listing many transactions and adding them up yourself.
- History: Grokzo keeps every transaction it has seen. `data_coverage` in results says how far back it goes.
"""

RO = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)

Period = Annotated[
    str | None,
    Field(
        description="Named period: today, yesterday, this_week, last_week, this_month, last_month, last_7_days, "
        "last_30_days, last_90_days, this_year, last_year, all_time. Ignored if from_date/to_date are given."
    ),
]
FromDate = Annotated[str | None, Field(description="Start date, inclusive, YYYY-MM-DD (or YYYY-MM).")]
ToDate = Annotated[str | None, Field(description="End date, inclusive, YYYY-MM-DD (or YYYY-MM). Default today.")]
AccountId = Annotated[
    str | None,
    Field(description="Optional account id from get_accounts. Default: all open accounts."),
]


def build_mcp(state: AppState, **server_kwargs: Any) -> MCPServer:
    s = state.settings
    tz = s.timezone
    mcp = MCPServer(
        name="grokzo",
        title="Grokzo (read-only Monzo)",
        description="Read-only access to your Monzo balances, pots and transactions.",
        instructions=INSTRUCTIONS,
        website_url="https://grokzo.com",
        version=state.version,
        **server_kwargs,
    )

    # ------------------------------------------------------------------ helpers
    async def call(name: str, fn):  # noqa: ANN001, ANN202
        started = time.monotonic()
        state.metrics.tool_called(name)
        try:
            return await fn()
        except BankAuthError as e:
            state.metrics.tool_error(name, "bank_auth")
            raise ToolError(str(e)) from None
        except BankError as e:
            state.metrics.tool_error(name, "bank")
            raise ToolError(str(e)) from None
        except (periods.PeriodError, ValueError) as e:
            state.metrics.tool_error(name, "bad_arguments")
            raise ToolError(str(e)) from None
        except ToolError:
            state.metrics.tool_error(name, "tool")
            raise
        except Exception:
            state.metrics.tool_error(name, "internal")
            log.exception("tool %s crashed", name)
            raise
        finally:
            # Log the tool name and timing only: never arguments or results.
            log.info("tool=%s ms=%d", name, (time.monotonic() - started) * 1000)

    async def accounts_for(account_id: str | None) -> list[Account]:
        accs = await state.sync.accounts()
        if account_id is None:
            return accs
        match = [a for a in accs if a.id == account_id]
        if not match:
            raise ToolError("unknown account_id; call get_accounts for valid ids")
        return match

    async def load(account_id: str | None, rng: periods.Range) -> tuple[list, dict]:
        """Transactions from the local archive after a best-effort freshness sync."""
        freshness: dict[str, Any] = {}
        try:
            await state.sync.ensure_fresh()
        except BankError as e:
            if state.db.stats()["transactions"] == 0:
                raise
            freshness = {"warning": f"Could not refresh from Monzo, showing stored data. {e}"}
        accs = await accounts_for(account_id) if account_id else None
        txs = state.db.transactions(
            account_ids=[a.id for a in accs] if accs is not None else None, since=rng.start, before=rng.end
        )
        return txs, freshness

    def coverage() -> dict[str, Any]:
        st = state.db.stats()
        last = state.sync.last_sync()
        return {
            "history_from": st["oldest"][:10] if st["oldest"] else None,
            "transactions_stored": st["transactions"],
            "last_synced": last.isoformat(timespec="seconds") if last else None,
        }

    def envelope(rng: periods.Range | None, freshness: dict, **body: Any) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if rng is not None:
            out["period"] = rng.to_dict()
        out.update(body)
        out["data_coverage"] = coverage()
        out.update(freshness)
        return out

    def amount_filter(v: str | float | None, name: str) -> int | None:
        if v is None or v == "":
            return None
        m = parse_major(v, "GBP")
        if m.minor < 0:
            raise ToolError(f"{name} must be positive (it is compared with the size of each transaction)")
        return m.minor

    # ------------------------------------------------------------------ tools
    @mcp.tool(annotations=RO)
    async def get_accounts() -> dict[str, Any]:
        """List the user's Monzo accounts (personal, joint) with ids, type, owners and currency.

        Call this first if you need an account_id, or to say which accounts exist. Other tools default to all open
        accounts, so you rarely need to pass an id.
        """

        async def run() -> dict[str, Any]:
            accs = await state.sync.accounts(include_closed=True)
            return envelope(
                None,
                {},
                timezone=tz.key,
                accounts=[
                    {
                        "id": a.id,
                        "type": a.type,
                        "description": a.description,
                        "owners": list(a.owners),
                        "currency": a.currency,
                        "opened": a.created.astimezone(tz).date().isoformat(),
                        "closed": a.closed,
                        "account_number_last4": a.account_number_last4,
                    }
                    for a in accs
                ],
            )

        return await call("get_accounts", run)

    @mcp.tool(annotations=RO)
    async def get_balance(account_id: AccountId = None) -> dict[str, Any]:
        """Current balance of the user's account(s), live from Monzo.

        Use for "what's my balance", "how much money do I have", "how much have I spent today".
        `balance` is the available balance (excludes pots); `total_balance` includes pots; `spent_today` is
        Monzo's own figure for today. With no account_id, returns every open account.
        """

        async def run() -> dict[str, Any]:
            out = []
            for a in await accounts_for(account_id):
                b = await state.provider.balance(a.id)
                out.append(
                    {
                        "account_id": a.id,
                        "account_type": a.type,
                        "balance": b.balance.to_dict(),
                        "total_balance_including_pots": b.total_balance.to_dict(),
                        "spent_today": b.spend_today.to_dict() if b.spend_today else None,
                    }
                )
            return {"as_of": datetime.now(UTC).astimezone(tz).isoformat(timespec="seconds"), "accounts": out}

        return await call("get_balance", run)

    @mcp.tool(annotations=RO)
    async def get_pots(account_id: AccountId = None, include_deleted: bool = False) -> dict[str, Any]:
        """List savings pots with their current balances and goals, live from Monzo.

        Use for "how much is in my pots", "how close am I to my savings goal". Returns each pot's name, balance,
        goal (if set) and a total across pots.
        """

        async def run() -> dict[str, Any]:
            pots_out = []
            total = 0
            currency = "GBP"
            for a in await accounts_for(account_id):
                for p in await state.provider.pots(a.id):
                    if p.deleted and not include_deleted:
                        continue
                    currency = p.balance.currency
                    if not p.deleted:
                        total += p.balance.minor
                    pots_out.append(
                        {
                            "id": p.id,
                            "account_id": p.account_id,
                            "name": p.name,
                            "balance": p.balance.to_dict(),
                            "goal": p.goal.to_dict() if p.goal else None,
                            "percent_of_goal": round(100 * p.balance.minor / p.goal.minor, 1) if p.goal else None,
                            "type": p.type,
                            "deleted": p.deleted,
                        }
                    )
            from grokzo.money import Money

            return {"pots": pots_out, "total_in_pots": Money(total, currency).to_dict()}

        return await call("get_pots", run)

    @mcp.tool(annotations=RO)
    async def get_transactions(
        period: Period = None,
        from_date: FromDate = None,
        to_date: ToDate = None,
        account_id: AccountId = None,
        limit: Annotated[int, Field(ge=1, le=200, description="Max transactions to return (newest first).")] = 50,
        include_declined: bool = False,
        include_pot_transfers: bool = True,
    ) -> dict[str, Any]:
        """List transactions in a date range, newest first.

        Use for "what did I spend yesterday", "show me today's transactions". Default period is last_7_days.
        Each item has id, date, time, amount, direction (debit/credit), name (merchant or counterparty),
        category and status (settled/pending/declined). Also returns totals for the whole range (not just the
        returned page), so you do not need to add amounts up yourself. For totals by merchant or category use the
        aggregation tools instead.
        """

        async def run() -> dict[str, Any]:
            rng = periods.resolve(period, from_date, to_date, tz, default="last_7_days")
            txs, fresh = await load(account_id, rng)
            f = an.Filter(include_declined=include_declined, include_internal=include_pot_transfers)
            hits = an.search(txs, f)
            return envelope(
                rng,
                fresh,
                totals=an.cashflow(hits),
                count=len(hits),
                returned=min(limit, len(hits)),
                truncated=len(hits) > limit,
                transactions=[an.tx_summary(t, tz) for t in hits[:limit]],
            )

        return await call("get_transactions", run)

    @mcp.tool(annotations=RO)
    async def get_transaction(
        transaction_id: Annotated[str, Field(pattern=r"^tx_[A-Za-z0-9]+$", description="A tx_... id.")],
    ) -> dict[str, Any]:
        """Full detail for one transaction: merchant (name, category, address, website), counterparty, notes,
        tags, category splits, local currency amount, settlement time, payment scheme and metadata.

        Use after a list or search tool when the user asks about one specific payment.
        """

        async def run() -> dict[str, Any]:
            t = state.db.transaction(transaction_id)
            if t is None:
                t = await state.provider.transaction(transaction_id)
            return {"transaction": an.tx_detail(t, tz)}

        return await call("get_transaction", run)

    @mcp.tool(annotations=RO)
    async def search_transactions(
        query: Annotated[
            str | None,
            Field(
                max_length=100,
                description="Words to find in merchant name, description, counterparty, notes or category. "
                "Case-insensitive; every word must match. E.g. 'amazon', 'jlcpcb', 'pret'.",
            ),
        ] = None,
        period: Period = None,
        from_date: FromDate = None,
        to_date: ToDate = None,
        min_amount: Annotated[
            str | float | None, Field(description="Minimum size in pounds, e.g. 100 (sign ignored).")
        ] = None,
        max_amount: Annotated[
            str | float | None, Field(description="Maximum size in pounds, e.g. 20 (sign ignored).")
        ] = None,
        direction: Annotated[
            Literal["debit", "credit"] | None, Field(description="debit = money out, credit = money in.")
        ] = None,
        category: Annotated[str | None, Field(description="Monzo category, e.g. groceries, eating_out.")] = None,
        account_id: AccountId = None,
        limit: Annotated[int, Field(ge=1, le=200)] = 25,
    ) -> dict[str, Any]:
        """Find transactions by merchant/text, amount, direction or category. Default period: all_time.

        Use for "find my last payment to JLCPCB", "how much have I spent at Amazon this month",
        "show me transactions over £100". Results are newest first, so the first match is the most recent.
        Returns `totals` across ALL matches (money_out is the spend at that merchant), plus the matches.
        """

        async def run() -> dict[str, Any]:
            if not any([query, min_amount, max_amount, direction, category, period, from_date, to_date]):
                raise ToolError("give at least a query, an amount bound, a direction, a category or a period")
            rng = periods.resolve(period, from_date, to_date, tz, default="all_time")
            txs, fresh = await load(account_id, rng)
            f = an.Filter(
                query=query,
                min_amount=amount_filter(min_amount, "min_amount"),
                max_amount=amount_filter(max_amount, "max_amount"),
                direction=direction,
                category=category,
            )
            hits = an.search(txs, f)
            return envelope(
                rng,
                fresh,
                query=query,
                totals=an.cashflow(hits),
                count=len(hits),
                truncated=len(hits) > limit,
                transactions=[an.tx_summary(t, tz) for t in hits[:limit]],
            )

        return await call("search_transactions", run)

    @mcp.tool(annotations=RO)
    async def spending_by_merchant(
        period: Period = None,
        from_date: FromDate = None,
        to_date: ToDate = None,
        account_id: AccountId = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 15,
    ) -> dict[str, Any]:
        """Total spending per merchant in a period, biggest first. Default period: this_month.

        Use for "where does my money go", "who did I spend most with last month", "top merchants".
        Each group has spent, refunded, net_spent and a transaction count.
        """

        async def run() -> dict[str, Any]:
            rng = periods.resolve(period, from_date, to_date, tz)
            txs, fresh = await load(account_id, rng)
            return envelope(rng, fresh, **an.by_merchant(txs, tz, limit))

        return await call("spending_by_merchant", run)

    @mcp.tool(annotations=RO)
    async def spending_by_category(
        period: Period = None,
        from_date: FromDate = None,
        to_date: ToDate = None,
        account_id: AccountId = None,
    ) -> dict[str, Any]:
        """Total spending per Monzo category (groceries, eating_out, transport, bills, shopping, ...) in a
        period, biggest first. Default period: this_month. Split transactions are counted per split.

        Use for "what did I spend on restaurants last month", "how much on groceries this year".
        """

        async def run() -> dict[str, Any]:
            rng = periods.resolve(period, from_date, to_date, tz)
            txs, fresh = await load(account_id, rng)
            return envelope(rng, fresh, **an.by_category(txs, tz))

        return await call("spending_by_category", run)

    @mcp.tool(annotations=RO)
    async def monthly_cashflow(
        month: Annotated[str | None, Field(description="Calendar month YYYY-MM. Default: current month.")] = None,
        months: Annotated[
            int,
            Field(
                ge=1,
                le=24,
                description="How many months to return, ending at `month`. Use 2 to compare with the previous month.",
            ),
        ] = 1,
        account_id: AccountId = None,
    ) -> dict[str, Any]:
        """Money in, money out and net per calendar month, with each month's top spending categories.

        Use for "how much did I spend this month", "did I save money last month", "compare this month with last
        month" (months=2). The current month is partial: `days_elapsed` says how far through it is.
        Pot transfers are reported separately and are not counted as in/out.
        """

        async def run() -> dict[str, Any]:
            end = periods.month_range(month, tz)
            ranges = [end]
            for _ in range(months - 1):
                prev_start = ranges[-1].start.astimezone(tz).date()  # type: ignore[union-attr]
                y, m = (prev_start.year, prev_start.month - 1) if prev_start.month > 1 else (prev_start.year - 1, 12)
                ranges.append(periods.month_range(f"{y:04d}-{m:02d}", tz))
            whole = periods.Range(ranges[-1].start, end.end, "months", tz)
            txs, fresh = await load(account_id, whole)
            now = datetime.now(UTC)
            out = []
            for r in reversed(ranges):
                in_month = [t for t in txs if r.contains(t.created)]
                cats = an.by_category(in_month, tz)
                total_days = (r.end - r.start).days  # type: ignore[operator]
                elapsed = min(total_days, max(0, (now - r.start).days + 1)) if r.start else total_days  # type: ignore[operator]
                out.append(
                    {
                        "month": r.label,
                        **an.cashflow(in_month),
                        "top_categories": [
                            {"category": g["name"], "net_spent": g["net_spent"]} for g in cats["groups"][:5]
                        ],
                        "complete": now >= r.end,
                        "days_elapsed": elapsed,
                        "days_in_month": total_days,
                    }
                )
            return envelope(None, fresh, timezone=tz.key, months=out)

        return await call("monthly_cashflow", run)

    @mcp.tool(annotations=RO)
    async def largest_transactions(
        period: Period = None,
        from_date: FromDate = None,
        to_date: ToDate = None,
        direction: Annotated[
            Literal["debit", "credit"], Field(description="debit = biggest payments out; credit = biggest money in.")
        ] = "debit",
        account_id: AccountId = None,
        limit: Annotated[int, Field(ge=1, le=50)] = 10,
    ) -> dict[str, Any]:
        """The biggest individual transactions in a period. Default: biggest payments out this month.

        Use for "what are my biggest expenses this month", "largest purchases this year". Excludes declined
        payments and pot transfers.
        """

        async def run() -> dict[str, Any]:
            rng = periods.resolve(period, from_date, to_date, tz)
            txs, fresh = await load(account_id, rng)
            return envelope(
                rng,
                fresh,
                direction=direction,
                transactions=[an.tx_summary(t, tz) for t in an.largest(txs, direction, limit)],
            )

        return await call("largest_transactions", run)

    @mcp.tool(annotations=RO)
    async def recurring_payments(
        include_inactive: Annotated[
            bool, Field(description="Also list recurring payments that seem to have stopped.")
        ] = False,
        account_id: AccountId = None,
    ) -> dict[str, Any]:
        """Best-effort list of recurring payments (subscriptions, bills, memberships, standing orders) detected
        from payment history: cadence (weekly/monthly/quarterly/yearly), typical amount, estimated monthly cost,
        last paid and next expected date.

        Use for "what subscriptions am I paying for", "how much do my regular bills cost per month". It is a
        heuristic over the stored history, not Monzo's own list of direct debits: say so when answering, and note
        that `confidence` is medium for irregular ones.
        """

        async def run() -> dict[str, Any]:
            rng = periods.resolve("all_time", None, None, tz)
            txs, fresh = await load(account_id, rng)
            result = an.recurring(txs, tz, datetime.now(UTC).astimezone(tz).date())
            if not include_inactive:
                result["recurring"] = [r for r in result["recurring"] if r["active"]]
            return envelope(None, fresh, method="heuristic over stored transaction history", **result)

        return await call("recurring_payments", run)

    return mcp
