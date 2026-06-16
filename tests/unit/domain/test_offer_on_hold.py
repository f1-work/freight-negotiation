"""Доменные мутаторы Hold: рождение на паузе, гейт our_price, события (ADR-0016)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from domain.aggregates import OfferContext
from domain.events import OfferContextHoldChanged
from domain.exceptions import OurPriceRequiredError
from domain.value_objects import Currency, OfferContextPrice
from tests._builders import activate_offer, make_offer_kwargs


def _offer() -> OfferContext:
    offer = OfferContext.create(**make_offer_kwargs())  # type: ignore[arg-type]
    offer.pull_events()  # сбросить OfferContextCreated
    return offer


def _price() -> OfferContextPrice:
    return OfferContextPrice(amount=Decimal("1000"), currency=Currency.EUR)


def test_created_offer_starts_on_hold_without_hold_event() -> None:
    offer = OfferContext.create(**make_offer_kwargs())  # type: ignore[arg-type]

    assert offer.on_hold is True
    # Начальное состояние, а не изменение: HoldChanged не записывается (ADR-0016).
    assert not any(isinstance(e, OfferContextHoldChanged) for e in offer.pull_events())


def test_release_hold_without_our_price_raises_and_keeps_hold() -> None:
    offer = _offer()  # our_price пуст по умолчанию

    with pytest.raises(OurPriceRequiredError):
        offer.release_hold()

    assert offer.on_hold is True
    assert offer.pull_events() == []


def test_release_hold_with_our_price_records_event() -> None:
    offer = _offer()
    offer.update_our_price(_price())
    offer.pull_events()

    offer.release_hold()

    events = offer.pull_events()
    assert len(events) == 1
    assert isinstance(events[0], OfferContextHoldChanged)
    assert events[0].old_hold is True
    assert events[0].new_hold is False
    assert offer.on_hold is False


def test_place_on_hold_records_event() -> None:
    offer = _offer()
    activate_offer(offer)  # вывести из стартовой паузы
    offer.pull_events()

    offer.place_on_hold()

    events = offer.pull_events()
    assert len(events) == 1
    event = events[0]
    assert isinstance(event, OfferContextHoldChanged)
    assert event.offer_id == offer.id
    assert event.old_hold is False
    assert event.new_hold is True
    assert offer.on_hold is True


def test_place_on_hold_noop_when_already_held() -> None:
    offer = _offer()  # рождён на паузе

    offer.place_on_hold()

    assert offer.pull_events() == []
    assert offer.on_hold is True


def test_release_hold_noop_when_not_held_even_without_price() -> None:
    # Гейт our_price действует только на реальное снятие: при on_hold=False
    # повторный release — идемпотентный no-op без исключения (передоставка).
    kwargs = make_offer_kwargs()
    # Прямой конструктор = регидрация: снятый с паузы оффер из БД.
    offer = OfferContext(id=kwargs.pop("offer_id"), _on_hold=False, **kwargs)  # type: ignore[arg-type]

    offer.release_hold()

    assert offer.pull_events() == []
    assert offer.on_hold is False
