import math
from decimal import ROUND_CEILING, Decimal

import pytest

from app.common import money


@pytest.mark.safety
@pytest.mark.parametrize(
    ("gross", "fee"),
    [(0, 0), (1, 1), (199, 1), (200, 1), (201, 2), (400, 2), (1000, 5), (1001, 6),
     (99_999, 500), (100_000, 500), (100_001, 501), (10_000_000, 50_000)],
)
def test_fee_examples(gross, fee):
    assert money.fee_for(gross) == fee


@pytest.mark.safety
def test_fee_matches_decimal_ceiling_over_range():
    for gross in range(0, 20_001):
        expected = int((Decimal(gross) * Decimal("0.005")).to_integral_value(rounding=ROUND_CEILING))
        assert money.fee_for(gross) == expected


@pytest.mark.parametrize("gross", [0, 1, 999, 1_000, 123_456_789, 10**15])
def test_split_balances(gross):
    g, fee, net = money.split(gross)
    assert g == gross and fee + net == gross and net >= 0 and fee >= 0


def test_fee_never_exceeds_half_percent_plus_one_paisa():
    for gross in range(0, 5_000, 7):
        assert money.fee_for(gross) <= math.floor(gross * 5 / 1000) + 1


@pytest.mark.parametrize("bad", [1.5, "100", None, True])
def test_fee_rejects_non_int(bad):
    with pytest.raises(TypeError):
        money.fee_for(bad)


def test_fee_rejects_negative():
    with pytest.raises(ValueError):
        money.fee_for(-1)


@pytest.mark.parametrize(
    ("amount", "ok"),
    [(1, True), (100, True), (10_000_000, True), (0, False), (-5, False), (10_000_001, False),
     (1.0, False), ("100", False), (True, False)],
)
def test_valid_amount(amount, ok):
    assert money.valid_amount(amount) is ok


@pytest.mark.parametrize(
    ("paise", "text"),
    [(0, "₹0.00"), (5, "₹0.05"), (100, "₹1.00"), (123456, "₹1,234.56"), (12345678, "₹1,23,456.78"),
     (123456789012, "₹1,23,45,67,890.12"), (-250, "-₹2.50")],
)
def test_format_inr_indian_grouping(paise, text):
    assert money.format_inr(paise) == text
