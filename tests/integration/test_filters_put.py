"""PUT /api/filters/ сохраняет активный фильтр (синглтон, wire-формат)."""

from __future__ import annotations

from typing import Any

from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.timocom.filters import TimocomSearchFilterModel

VALID_FILTER: dict[str, Any] = {
    "startLocation": {
        "objectType": "postalCodeAreasArray",
        "postalCodeAreas": [{"country": "DE", "postalCodes": ["40", "41"]}],
    },
    "destinationLocation": {
        "objectType": "postalCodeAreasArray",
        "postalCodeAreas": [{"country": "IT", "postalCodes": []}],
    },
    "lengthRange_m": {"inclusiveMinimum": 1, "inclusiveMaximum": 100},
    "weightRange_t": {"inclusiveMinimum": 1, "inclusiveMaximum": 100},
    "vehicleProperties": {"body": ["CURTAIN_SIDER", "MEGA", "TAUTLINER"]},
}


async def _row_count(session: AsyncSession) -> int:
    return (
        await session.execute(select(func.count()).select_from(TimocomSearchFilterModel))
    ).scalar_one()


async def _stored_filters(session: AsyncSession) -> dict[str, Any]:
    return (
        await session.execute(
            select(TimocomSearchFilterModel.filters).where(TimocomSearchFilterModel.id == 1)
        )
    ).scalar_one()


async def test_put_persists_filter_in_wire_format(
    api_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    response = await api_client.put("/api/filters/", json=VALID_FILTER)

    assert response.status_code == 200
    # Тело-ответ = сохранённый объект (голый, без обёртки).
    assert response.json() == VALID_FILTER

    # Ровно одна строка id=1; filters побайтово = отправленному.
    assert await _row_count(db_session) == 1
    assert await _stored_filters(db_session) == VALID_FILTER


async def test_repeated_put_keeps_single_active_row(
    api_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    await api_client.put("/api/filters/", json=VALID_FILTER)

    replacement: dict[str, Any] = {
        **VALID_FILTER,
        "weightRange_t": {"inclusiveMinimum": 5, "inclusiveMaximum": 40},
        "vehicleProperties": {"body": ["MEGA"]},
    }
    response = await api_client.put("/api/filters/", json=replacement)

    assert response.status_code == 200
    assert response.json() == replacement
    # Замена, не накопление: по-прежнему одна строка с новым значением.
    assert await _row_count(db_session) == 1
    assert await _stored_filters(db_session) == replacement
