"""`build_payload`: фильтр + штампованные поля запроса search."""

from __future__ import annotations

from app.timocom.sync import SYNC_FALLBACK_FILTERS, build_payload


def test_build_payload_stamps_request_fields() -> None:
    filters = {"startLocation": {"x": 1}, "vehicleProperties": {"body": []}}

    payload = build_payload(filters, max_results=30)

    assert payload["maxResults"] == 30
    assert payload["firstResult"] == 0
    assert "inclusiveRightUpperBoundDateTime" in payload
    # Пользовательские ключи фильтра сохранены без изменений.
    assert payload["startLocation"] == {"x": 1}
    assert payload["vehicleProperties"] == {"body": []}


def test_build_payload_uses_default_filters_shape() -> None:
    payload = build_payload(SYNC_FALLBACK_FILTERS, max_results=10)

    assert payload["maxResults"] == 10
    assert payload["firstResult"] == 0
    # Дефолт — широкий catch-all DE→DE без регионов и без типов кузова.
    assert payload["startLocation"]["postalCodeAreas"][0] == {"country": "DE", "postalCodes": []}
    assert payload["destinationLocation"]["postalCodeAreas"][0] == {
        "country": "DE",
        "postalCodes": [],
    }
    assert payload["vehicleProperties"]["body"] == []
