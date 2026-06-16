"""Рендер welcome: формат subject, пропуск None-полей, отсутствие цены."""

from __future__ import annotations

from decimal import Decimal

from domain.aggregates import OfferContext
from domain.value_objects import (
    CargoInfo,
    Currency,
    OfferContact,
    OfferContextPrice,
    VehicleProperties,
)
from tests._builders import make_offer_kwargs, make_route_point

SUBJECT_STATIC = "Ваш грузовой оффер на TimoCom"


def _offer(**overrides: object) -> OfferContext:
    return OfferContext.create(**make_offer_kwargs(**overrides))


def _body(**overrides: object) -> str:
    from app.email.welcome import welcome_body

    return welcome_body(_offer(**overrides))


def test_subject_contains_timocom_id() -> None:
    from app.email.welcome import welcome_subject

    assert welcome_subject(_offer(), static=SUBJECT_STATIC) == f"[TC-0001] {SUBJECT_STATIC}"


def test_body_has_greeting_route_cargo_vehicle() -> None:
    body = _body()
    assert "Hans" in body and "Müller" in body
    assert "Погрузка:" in body and "Выгрузка:" in body
    assert "Палеты" in body
    assert "CURTAIN_SIDER" in body


def test_price_never_included() -> None:
    # Оффер с заполненной ценой → в письме ни суммы, ни валюты.
    body = _body(
        customer_price=OfferContextPrice(amount=Decimal("1200"), currency=Currency.EUR),
    )
    assert "1200" not in body
    assert "EUR" not in body


def test_none_fields_skipped() -> None:
    # Минимальный оффер: пустой груз, пустой транспорт, без даты в маршруте.
    body = _body(
        cargo=CargoInfo(),
        vehicle_properties=VehicleProperties(),
        loading=[make_route_point(scheduled_date=None)],
        unloading=[
            make_route_point(
                country="PL", city="Warszawa", postal_code="00-001", scheduled_date=None
            )
        ],
        contact=OfferContact(first_name="Anna", last_name="Kowalska"),
    )
    assert "Груз:" not in body
    assert "Кузов:" not in body
    assert "Тип ТС:" not in body
    # Нет пустых строк-заглушек: подряд не более одной пустой строки между блоками.
    assert "\n\n\n" not in body
    # Маршрут без даты — без скобок.
    assert "(" not in body
