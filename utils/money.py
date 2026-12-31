"""Money helpers for the wallet (amounts are Decimal, shown as ৳)."""
import re
from decimal import Decimal, InvalidOperation

MAX_AMOUNT = Decimal("1000000")


def parse_amount(text) -> Decimal | None:
    """'500' or '120.50' → Decimal; anything else (or <= 0, too big) → None."""
    t = (text or "").strip().replace(",", "")
    if not re.fullmatch(r"\d{1,9}(\.\d{1,2})?", t):
        return None
    try:
        v = Decimal(t)
    except InvalidOperation:
        return None
    return v if 0 < v <= MAX_AMOUNT else None


def money(x) -> str:
    x = Decimal(x or 0)
    return f"৳{int(x):,}" if x == x.to_integral_value() else f"৳{x:,.2f}"


def signed(x) -> str:
    x = Decimal(x or 0)
    return ("+" if x >= 0 else "−") + money(abs(x))
