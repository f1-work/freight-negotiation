"""Доменный мутатор `update_our_price`: событие + идемпотентность."""

from __future__ import annotations

from decimal import Decimal

import pytest

from domain.aggregates import OfferContext
from domain.events import OfferOurPriceChanged
from domain.exceptions import OurPriceRequiredError
from domain.value_objects import Currency, OfferContextPrice
from tests._builders import make_offer_kwargs


def _offer() -> OfferContext:
    offer = OfferContext.create(**make_offer_kwargs())  # type: ignore[arg-type]
    offer.pull_events()  # сбросить OfferContextCreated
    return offer


def test_records_event_on_change() -> None:
    offer = _offer()  # our_price пуст по умолчанию
    new = OfferContextPrice(amount=Decimal("1000"), currency=Currency.EUR)

    offer.update_our_price(new)

    events = offer.pull_events()
    assert len(events) == 1
    event = events[0]
    assert isinstance(event, OfferOurPriceChanged)
    assert event.offer_id == offer.id
    assert event.old_price == OfferContextPrice()
    assert event.new_price == new
    assert offer.our_price == new


def test_noop_when_equal_value() -> None:
    offer = _offer()
    offer.update_our_price(OfferContextPrice(amount=Decimal("1000"), currency=Currency.EUR))
    offer.pull_events()  # сбросить первое событие

    offer.update_our_price(OfferContextPrice(amount=Decimal("1000"), currency=Currency.EUR))

    assert offer.pull_events() == []


def test_noop_when_set_to_same_empty() -> None:
    offer = _offer()  # our_price = empty
    offer.update_our_price(OfferContextPrice())
    assert offer.pull_events() == []


def test_emptying_defined_price_is_rejected() -> None:
    """Установленную цену нельзя сменить на пустую (ADR-0016)."""
    offer = _offer()
    defined = OfferContextPrice(amount=Decimal("1000"), currency=Currency.EUR)
    offer.update_our_price(defined)
    offer.pull_events()

    with pytest.raises(OurPriceRequiredError):
        offer.update_our_price(OfferContextPrice())

    assert offer.our_price == defined
    assert offer.pull_events() == []
