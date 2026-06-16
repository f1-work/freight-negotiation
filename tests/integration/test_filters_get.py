"""GET /api/filters/ отдаёт сохранённый фильтр или дефолт на пустом хранилище.

Также проверяем, что HTML-редактор раздаётся из того же приложения (same-origin).
"""

from __future__ import annotations

from httpx import AsyncClient

from app.api.schemas import DEFAULT_FILTERS
from tests.integration.test_filters_put import VALID_FILTER


async def test_get_returns_defaults_on_empty_store(api_client: AsyncClient) -> None:
    response = await api_client.get("/api/filters/")

    assert response.status_code == 200
    assert response.json() == {"filters": DEFAULT_FILTERS}


async def test_get_returns_saved_filter_after_put(api_client: AsyncClient) -> None:
    await api_client.put("/api/filters/", json=VALID_FILTER)

    response = await api_client.get("/api/filters/")

    assert response.status_code == 200
    assert response.json() == {"filters": VALID_FILTER}


async def test_editor_html_served_same_origin(api_client: AsyncClient) -> None:
    response = await api_client.get("/")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    # Редактор бьёт по относительному пути (same-origin), не по localhost-хардкоду.
    assert "/api/filters/" in response.text
    assert "http://localhost:8000/api/filters/" not in response.text
