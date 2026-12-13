"""Money rules. All amounts are integer paise (1 rupee = 100 paise). No floats.

Fee policy (PLAN §1): 0.5% MDR charged per (merchant, settlement window), rounded
UP to the next paisa: ``fee = ceil(gross * 5 / 1000)``; ``net = gross - fee``.
"""

from __future__ import annotations

FEE_NUMERATOR = 5
FEE_DENOMINATOR = 1000

MIN_AMOUNT_PAISE = 1
#: ₹1,00,000 — the standard per-transaction UPI P2M cap.
MAX_AMOUNT_PAISE = 10_000_000


def _require_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int number of paise, got {type(value).__name__}")
    return value


def fee_for(gross_paise: int) -> int:
    gross = _require_int(gross_paise, "gross_paise")
    if gross < 0:
        raise ValueError("gross must be >= 0")
    return (gross * FEE_NUMERATOR + FEE_DENOMINATOR - 1) // FEE_DENOMINATOR


def net_for(gross_paise: int) -> int:
    return gross_paise - fee_for(gross_paise)


def split(gross_paise: int) -> tuple[int, int, int]:
    """Return (gross, fee, net)."""
    fee = fee_for(gross_paise)
    return gross_paise, fee, gross_paise - fee


def valid_amount(amount_paise: object) -> bool:
    if isinstance(amount_paise, bool) or not isinstance(amount_paise, int):
        return False
    return MIN_AMOUNT_PAISE <= amount_paise <= MAX_AMOUNT_PAISE


def format_inr(paise: int) -> str:
    """Format paise as Indian-grouped rupees, e.g. 123456789 -> '₹12,34,567.89'."""
    p = _require_int(paise, "paise")
    sign = "-" if p < 0 else ""
    p = abs(p)
    rupees, rem = divmod(p, 100)
    digits = str(rupees)
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups: list[str] = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        digits = ",".join([*groups, tail])
    return f"{sign}₹{digits}.{rem:02d}"
