"""Date ranges in the user's local time (Europe/London by default).

Tools take `from_date`/`to_date` as inclusive calendar dates or a named `period`, because that is how people
ask ("yesterday", "last month"). Internally a range is a half-open UTC interval [start, end).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

PERIODS = (
    "today",
    "yesterday",
    "this_week",
    "last_week",
    "this_month",
    "last_month",
    "last_7_days",
    "last_30_days",
    "last_90_days",
    "this_year",
    "last_year",
    "all_time",
)

MAX_SPAN_DAYS = 3660


class PeriodError(ValueError):
    pass


@dataclass(frozen=True)
class Range:
    start: datetime | None  # UTC, inclusive; None = beginning of history
    end: datetime  # UTC, exclusive
    label: str
    tz: ZoneInfo

    def contains(self, dt: datetime) -> bool:
        return (self.start is None or dt >= self.start) and dt < self.end

    def to_dict(self) -> dict:
        local_end = (self.end.astimezone(self.tz) - timedelta(microseconds=1)).date()
        return {
            "label": self.label,
            "from": self.start.astimezone(self.tz).date().isoformat() if self.start else None,
            "to": local_end.isoformat(),
            "timezone": self.tz.key,
        }


def _midnight(d: date, tz: ZoneInfo) -> datetime:
    return datetime.combine(d, time.min, tzinfo=tz).astimezone(UTC)


def _parse_date(value: str, field: str) -> date:
    v = value.strip()
    try:
        if len(v) == 7:  # YYYY-MM
            return date.fromisoformat(v + "-01")
        return date.fromisoformat(v[:10])
    except ValueError:
        raise PeriodError(f"{field} must be a date like 2026-10-06, got {value!r}") from None


def _month_start(d: date) -> date:
    return d.replace(day=1)


def _add_months(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    return date(d.year + y, m + 1, 1)


def named_period(name: str, today: date, tz: ZoneInfo) -> Range:
    n = name.strip().lower().replace(" ", "_").replace("-", "_")
    if n == "today":
        a, b = today, today + timedelta(days=1)
    elif n == "yesterday":
        a, b = today - timedelta(days=1), today
    elif n == "this_week":
        a = today - timedelta(days=today.weekday())
        b = today + timedelta(days=1)
    elif n == "last_week":
        b = today - timedelta(days=today.weekday())
        a = b - timedelta(days=7)
    elif n == "this_month":
        a, b = _month_start(today), today + timedelta(days=1)
    elif n == "last_month":
        b = _month_start(today)
        a = _add_months(b, -1)
    elif n in ("last_7_days", "last_30_days", "last_90_days"):
        days = int(n.split("_")[1])
        a, b = today - timedelta(days=days - 1), today + timedelta(days=1)
    elif n == "this_year":
        a, b = date(today.year, 1, 1), today + timedelta(days=1)
    elif n == "last_year":
        a, b = date(today.year - 1, 1, 1), date(today.year, 1, 1)
    elif n == "all_time":
        return Range(None, _midnight(today + timedelta(days=1), tz), "all_time", tz)
    else:
        raise PeriodError(f"unknown period {name!r}; use one of: {', '.join(PERIODS)}")
    return Range(_midnight(a, tz), _midnight(b, tz), n, tz)


def resolve(
    period: str | None,
    from_date: str | None,
    to_date: str | None,
    tz: ZoneInfo,
    now: datetime | None = None,
    default: str = "this_month",
) -> Range:
    """Turn tool arguments into a Range. Explicit dates win over `period`."""
    now = now or datetime.now(UTC)
    today = now.astimezone(tz).date()
    if from_date or to_date:
        a = _parse_date(from_date, "from_date") if from_date else None
        b = _parse_date(to_date, "to_date") if to_date else today
        if to_date and len(to_date.strip()) == 7:  # a month given as to_date means the whole month
            b = _add_months(b, 1) - timedelta(days=1)
        if a and a > b:
            raise PeriodError("from_date is after to_date")
        if a and (b - a).days > MAX_SPAN_DAYS:
            raise PeriodError("range is longer than 10 years")
        label = f"{a.isoformat() if a else 'start'}..{b.isoformat()}"
        return Range(_midnight(a, tz) if a else None, _midnight(b + timedelta(days=1), tz), label, tz)
    return named_period(period or default, today, tz)


def month_range(month: str | None, tz: ZoneInfo, now: datetime | None = None) -> Range:
    """A calendar month given as YYYY-MM (default: the current month)."""
    now = now or datetime.now(UTC)
    if month:
        m = month.strip()
        if len(m) != 7:
            raise PeriodError(f"month must look like 2026-10, got {month!r}")
        start = _parse_date(m, "month")
    else:
        start = _month_start(now.astimezone(tz).date())
    return Range(_midnight(start, tz), _midnight(_add_months(start, 1), tz), start.strftime("%Y-%m"), tz)
