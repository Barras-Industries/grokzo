"""Money as integer minor units. Never floats.

Monzo (and Open Banking) report amounts in minor units (pence for GBP). We keep them as ints end to end and
only format at the edge, so totals are exact.
"""

from __future__ import annotations

from dataclasses import dataclass

# ISO 4217 exponents for currencies we are likely to see on a UK card. Anything else defaults to 2.
_EXPONENT = {"JPY": 0, "KRW": 0, "ISK": 0, "HUF": 2, "BHD": 3, "KWD": 3, "JOD": 3, "OMR": 3, "TND": 3}
_SYMBOL = {"GBP": "£", "EUR": "€", "USD": "$"}


def exponent(currency: str) -> int:
    return _EXPONENT.get(currency.upper(), 2)


@dataclass(frozen=True, slots=True)
class Money:
    minor: int
    currency: str

    def __post_init__(self) -> None:
        if not isinstance(self.minor, int) or isinstance(self.minor, bool):
            raise TypeError("Money.minor must be an int (minor units)")
        if len(self.currency) != 3 or not self.currency.isalpha():
            raise ValueError(f"bad currency code {self.currency!r}")
        object.__setattr__(self, "currency", self.currency.upper())

    def decimal_str(self) -> str:
        """Exact decimal string, e.g. -1234 GBP -> '-12.34'."""
        exp = exponent(self.currency)
        sign = "-" if self.minor < 0 else ""
        whole, frac = divmod(abs(self.minor), 10**exp)
        return f"{sign}{whole}" if exp == 0 else f"{sign}{whole}.{frac:0{exp}d}"

    def display(self) -> str:
        """Human string, e.g. '-£12.34' or '-12.34 SEK'."""
        exp = exponent(self.currency)
        sign = "-" if self.minor < 0 else ""
        whole, frac = divmod(abs(self.minor), 10**exp)
        body = f"{whole:,}" if exp == 0 else f"{whole:,}.{frac:0{exp}d}"
        sym = _SYMBOL.get(self.currency)
        return f"{sign}{sym}{body}" if sym else f"{sign}{body} {self.currency}"

    def to_dict(self) -> dict:
        """Shape every tool uses for an amount: exact minor units plus a decimal string and display form."""
        return {
            "minor_units": self.minor,
            "value": self.decimal_str(),
            "currency": self.currency,
            "display": self.display(),
        }

    def __add__(self, other: Money) -> Money:
        if other.currency != self.currency:
            raise ValueError(f"cannot add {self.currency} and {other.currency}")
        return Money(self.minor + other.minor, self.currency)

    def __neg__(self) -> Money:
        return Money(-self.minor, self.currency)

    def __abs__(self) -> Money:
        return Money(abs(self.minor), self.currency)


def parse_major(value: str | int | float, currency: str = "GBP") -> Money:
    """Parse a user-supplied major-unit amount ('100', '12.5', 100) into Money without float rounding."""
    from decimal import Decimal, InvalidOperation

    try:
        d = Decimal(str(value).strip().lstrip("£€$").replace(",", ""))
    except InvalidOperation as e:
        raise ValueError(f"not an amount: {value!r}") from e
    if not d.is_finite():
        raise ValueError(f"not an amount: {value!r}")
    scaled = d.scaleb(exponent(currency))
    if scaled != scaled.to_integral_value():
        raise ValueError(f"too many decimal places for {currency}: {value!r}")
    return Money(int(scaled), currency)
