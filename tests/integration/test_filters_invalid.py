"""Невалидный PUT отбивается 422 и НЕ меняет хранилище."""

from __future__ import annotations

import copy
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.timocom.filters import TimocomSearchFilterModel
from tests.integration.test_filters_put import VALID_FILTER


def _mutate(**overrides: Any) -> dict[str, Any]:
    body = copy.deepcopy(VALID_FILTER)
    body.update(overrides)
    return body


INVALID_BODIES: list[dict[str, Any]] = [
    # перевёрнутый диапазон (inclusiveMinimum > inclusiveMaximum)
    _mutate(lengthRange_m={"inclusiveMinimum": 100, "inclusiveMaximum": 1}),
    _mutate(vehicleProperties={"body": ["JUMBO"]}),  # неизвестный кузов
    _mutate(unexpectedField=1),  # лишнее поле (extra=forbid)
    {"vehicleProperties": {"body": ["MEGA"]}},  # отсутствуют обязательные секции
]


@pytest.mark.parametrize("body", INVALID_BODIES)
async def test_invalid_put_rejected_and_store_unchanged(
    api_client: AsyncClient,
    db_session: AsyncSession,
    body: dict[str, Any],
) -> None:
    # Сначала кладём валидный фильтр.
    await api_client.put("/api/filters/", json=VALID_FILTER)

    response = await api_client.put("/api/filters/", json=body)
    assert response.status_code == 422

    # Хранилище не изменилось: прежний валидный фильтр на месте.
    stored = (
        await db_session.execute(
            select(TimocomSearchFilterModel.filters).where(TimocomSearchFilterModel.id == 1)
        )
    ).scalar_one()
    assert stored == VALID_FILTER
