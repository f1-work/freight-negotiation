"""Граничная схема `TimocomSearchFilter`: принимает форму редактора, бьёт мусор."""

from __future__ import annotations

import copy
from typing import Any

import pytest
from pydantic import ValidationError

from app.api.schemas import DEFAULT_FILTERS, TimocomSearchFilter


def _valid() -> dict[str, Any]:
    body = copy.deepcopy(DEFAULT_FILTERS)
    body["startLocation"]["postalCodeAreas"][0]["postalCodes"] = ["40", "41"]
    return body


def test_valid_mock_payload_parses() -> None:
    model = TimocomSearchFilter.model_validate(_valid())
    # round-trip сохраняет wire-формат (enum'ы → строки).
    assert model.model_dump(mode="json") == _valid()


def test_empty_body_list_is_allowed() -> None:
    body = _valid()
    body["vehicleProperties"]["body"] = []
    assert TimocomSearchFilter.model_validate(body).vehicleProperties.body == []


def test_inverted_range_rejected() -> None:
    body = _valid()
    body["lengthRange_m"] = {"inclusiveMinimum": 100, "inclusiveMaximum": 1}
    with pytest.raises(ValidationError):
        TimocomSearchFilter.model_validate(body)


def test_unknown_vehicle_body_rejected() -> None:
    body = _valid()
    body["vehicleProperties"]["body"] = ["JUMBO"]
    with pytest.raises(ValidationError):
        TimocomSearchFilter.model_validate(body)


def test_extra_field_rejected() -> None:
    body = _valid()
    body["unexpectedField"] = 1
    with pytest.raises(ValidationError):
        TimocomSearchFilter.model_validate(body)


def test_missing_required_section_rejected() -> None:
    body = _valid()
    del body["vehicleProperties"]
    with pytest.raises(ValidationError):
        TimocomSearchFilter.model_validate(body)


def test_non_iso_country_rejected() -> None:
    # Защита границы от stored XSS: payload в `country` не должен дойти до
    # редактора, который подставляет его в HTML (`src`/`alt` флага).
    body = _valid()
    body["startLocation"]["postalCodeAreas"][0]["country"] = '"><img src=x onerror=alert(1)>'
    with pytest.raises(ValidationError):
        TimocomSearchFilter.model_validate(body)


def test_non_alphanumeric_postal_code_rejected() -> None:
    body = _valid()
    body["startLocation"]["postalCodeAreas"][0]["postalCodes"] = ['"><svg onload=alert(1)>']
    with pytest.raises(ValidationError):
        TimocomSearchFilter.model_validate(body)
