"""Билдеры доменных объектов для тестов — минимум кода в самих тестах."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from domain.aggregates import OfferContext
from domain.value_objects import (
    CargoInfo,
    Currency,
    Customer,
    OfferContact,
    OfferContextPrice,
    OfferId,
    RoutePoint,
    TimocomId,
    VehicleBody,
    VehicleProperties,
)


def make_route_point(
    *,
    country: str = "DE",
    city: str = "München",
    postal_code: str = "80331",
    scheduled_date: date | None = date(2026, 6, 10),
) -> RoutePoint:
    return RoutePoint(
        country=country,
        city=city,
        postal_code=postal_code,
        scheduled_date=scheduled_date,
    )


def make_offer_kwargs(**overrides: object) -> dict[str, object]:
    """Полный набор аргументов `OfferContext.create`, с возможностью override."""
    data: dict[str, object] = {
        "offer_id": OfferId.generate(),
        "timocom_id": TimocomId("TC-0001"),
        "customer_price": OfferContextPrice(amount=Decimal("1200"), currency=Currency.EUR),
        "loading": [make_route_point()],
        "unloading": [make_route_point(country="PL", city="Warszawa", postal_code="00-001")],
        "cargo": CargoInfo(
            freight_description="Палеты",
            weight_t=12.0,
            length_m=13.6,
            distance_km=900,
        ),
        "vehicle_properties": VehicleProperties(body=[VehicleBody.CURTAIN_SIDER]),
        "customer": Customer(name="Spedition Müller GmbH"),
        "contact": OfferContact(
            first_name="Hans",
            last_name="Müller",
            email="hans@spedition-mueller.de",
        ),
    }
    data.update(overrides)
    return data


def activate_offer(
    offer: OfferContext,
    *,
    amount: str = "1000",
    currency: Currency = Currency.EUR,
) -> None:
    """Выводит оффер из стартовой паузы: ставит `our_price` и снимает Hold (ADR-0016).

    Для тестов, которым нужен «рабочий» оффер (авто-анализ не гейтится).
    Эмитит `OfferOurPriceChanged` и `OfferContextHoldChanged` — тесты,
    чувствительные к набору событий, должны сбросить их `pull_events()`.
    """
    offer.update_our_price(OfferContextPrice(amount=Decimal(amount), currency=currency))
    offer.release_hold()
