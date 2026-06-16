"""Unit-тесты ACL-маппера TimoCom: happy-path, best-effort+WARN, подмена email.

Чистый маппер — тестируется на словарях из записанной sandbox-фикстуры.
"""

from __future__ import annotations

import copy
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from app.timocom.mapper import TimocomOfferMapper
from domain.value_objects import Currency, VehicleBody, VehicleType
from tests._fakes.timocom import load_fixture


def _first_detail() -> dict[str, Any]:
    return copy.deepcopy(load_fixture("details.json")["payload"][0])


# --- happy-path ------------------------------------------------------------


def test_happy_path_maps_core_fields() -> None:
    offer, thread = TimocomOfferMapper().to_offer(_first_detail())

    assert offer.timocom_id.value == "u5TOQLkKQamQWMz3oJ-fKw"
    assert offer.customer.name == "TC-Test"
    assert offer.contact.first_name == "Erika"
    assert offer.contact.last_name == "Mustermann"
    assert offer.contact.email == "example@example.de"
    assert offer.customer_price.amount == Decimal("950.0")
    assert offer.customer_price.currency is Currency.EUR
    assert thread.offer_id == offer.id


def test_happy_path_maps_route_cargo_vehicle_and_z_datetime() -> None:
    offer, _ = TimocomOfferMapper().to_offer(_first_detail())

    def legs(points: Any) -> list[tuple[str, str, str]]:
        return [(p.country, p.city, p.postal_code) for p in points]

    assert legs(offer.loading) == [("DE", "Berlin", "10110")]
    assert offer.loading[0].scheduled_date is not None
    assert legs(offer.unloading) == [("IT", "Roma", "00144")]
    assert offer.cargo.freight_description == "5 Paletten"
    assert offer.cargo.length_m == 13.6
    assert offer.cargo.distance_km == 1524
    assert VehicleBody.CURTAIN_SIDER in offer.vehicle_properties.body
    assert VehicleType.TRAILER in offer.vehicle_properties.type
    # creationDateTime с суффиксом Z → aware UTC.
    assert offer.creation_datetime == datetime(2026, 5, 12, 6, 41, 9, tzinfo=UTC)


# --- best-effort + WARN ----------------------------------------------------


def test_empty_customer_and_contact_get_placeholders() -> None:
    detail = _first_detail()
    detail["customer"] = {"name": ""}
    detail["contactPerson"] = {"firstName": "", "lastName": None, "email": None}

    offer, _ = TimocomOfferMapper().to_offer(detail)

    assert offer.customer.name == "N/A"
    assert offer.contact.first_name == "N/A"
    assert offer.contact.last_name == "N/A"
    assert offer.contact.email is None  # «N/A» недопустим как email → None


def test_missing_or_bad_price_becomes_empty() -> None:
    mapper = TimocomOfferMapper()

    no_price = _first_detail()
    no_price.pop("price")
    assert mapper.to_offer(no_price)[0].customer_price.is_empty

    non_positive = _first_detail()
    non_positive["price"] = {"amount": 0, "currency": "EUR"}
    assert mapper.to_offer(non_positive)[0].customer_price.is_empty

    unknown_currency = _first_detail()
    unknown_currency["price"] = {"amount": 100, "currency": "XYZ"}
    assert mapper.to_offer(unknown_currency)[0].customer_price.is_empty


def test_missing_route_side_synthesizes_placeholder_point() -> None:
    detail = _first_detail()
    # Убираем все UNLOADING — create_offer требует ≥1, маппер обязан синтезировать.
    detail["loadingPlaces"] = [
        p for p in detail["loadingPlaces"] if p.get("loadingType") == "LOADING"
    ]

    offer, _ = TimocomOfferMapper().to_offer(detail)

    assert len(offer.unloading) == 1
    assert offer.unloading[0].country == "N/A"
    assert offer.unloading[0].city == "N/A"


def test_unknown_vehicle_enum_value_is_dropped() -> None:
    detail = _first_detail()
    detail["vehicleProperties"]["body"] = ["CURTAIN_SIDER", "NOT_A_REAL_BODY"]

    offer, _ = TimocomOfferMapper().to_offer(detail)

    assert offer.vehicle_properties.body == (VehicleBody.CURTAIN_SIDER,)


def test_offer_with_no_route_at_all_is_still_built() -> None:
    detail = _first_detail()
    detail["loadingPlaces"] = []

    offer, _ = TimocomOfferMapper().to_offer(detail)

    assert len(offer.loading) == 1
    assert len(offer.unloading) == 1


# --- подмена email ---------------------------------------------------------


def test_override_applies_to_every_offer_including_without_email() -> None:
    override = "test-inbox@example.com"
    mapper = TimocomOfferMapper(contact_email_override=override)

    with_email = _first_detail()
    assert mapper.to_offer(with_email)[0].contact.email == override

    without_email = _first_detail()
    without_email["contactPerson"]["email"] = None
    assert mapper.to_offer(without_email)[0].contact.email == override


def test_without_override_uses_real_email_or_none() -> None:
    mapper = TimocomOfferMapper()

    real = _first_detail()
    assert mapper.to_offer(real)[0].contact.email == "example@example.de"

    invalid = _first_detail()
    invalid["contactPerson"]["email"] = "not-an-email"
    assert mapper.to_offer(invalid)[0].contact.email is None
