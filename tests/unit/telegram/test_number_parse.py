"""Строгий парсер «всё сообщение — число» (`parse_number_message`)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.telegram.updates import parse_number_message
from domain.value_objects import Currency


@pytest.mark.parametrize(
    ("text", "amount", "currency"),
    [
        ("1000", Decimal("1000"), None),
        ("1 000", Decimal("1000"), None),
        ("1000,5", Decimal("1000.5"), None),
        ("1000.50", Decimal("1000.50"), None),
        ("1000 EUR", Decimal("1000"), Currency.EUR),
        ("eur 1000", Decimal("1000"), Currency.EUR),
        ("€1000", Decimal("1000"), Currency.EUR),
        ("1000€", Decimal("1000"), Currency.EUR),
        ("1 000 PLN", Decimal("1000"), Currency.PLN),
    ],
)
def test_parses_valid_numbers(text: str, amount: Decimal, currency: Currency | None) -> None:
    parsed = parse_number_message(text)
    assert parsed is not None
    assert parsed.amount == amount
    assert parsed.currency == currency


@pytest.mark.parametrize(
    "text",
    ["цена 1000", "1000 договоримся", "abc", "", "   ", "EUR", "0", "-100", "1.000,50"],
)
def test_rejects_non_numbers(text: str) -> None:
    assert parse_number_message(text) is None
