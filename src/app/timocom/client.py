"""`TimocomClient` — низкоуровневый доступ к TimoCom Freight-Exchange API.

Асинхронный httpx-клиент: не блокирует event-loop воркера. Basic-auth берётся из
`Settings`; ошибки HTTP поднимаются `raise_for_status` и ловятся poll-loop'ом (тик
пропущен, процесс жив). Два эндпоинта одинакового shape `{objectType, meta,
payload}`: `search` (POST, контакты пустые) и `fetch_details` (GET ?ids=, контакты
заполнены).
"""

from __future__ import annotations

import base64
from typing import Any, cast

import httpx

from app.platform.config import Settings

_ACCEPT = "application/json, application/problem+json"


class TimocomClient:
    """Тонкая обёртка над `httpx.AsyncClient` с Basic-auth TimoCom."""

    def __init__(
        self,
        base_url: str,
        *,
        username: str,
        password: str,
        timeout: float = 30.0,
    ) -> None:
        token = base64.b64encode(f"{username}:{password}".encode()).decode()
        self._base_url = base_url.rstrip("/")
        self._client = httpx.AsyncClient(
            timeout=timeout,
            headers={
                "Authorization": f"Basic {token}",
                "Accept": _ACCEPT,
                "User-Agent": "timocom-freight-client/1.0",
            },
        )

    @classmethod
    def from_settings(cls, settings: Settings) -> TimocomClient:
        return cls(
            settings.timocom_api_base_url,
            username=settings.timocom_username,
            password=settings.timocom_password,
        )

    async def search(self, payload: dict[str, Any]) -> dict[str, Any]:
        """POST /freight-offers/search — список офферов (contactPerson/customer пустые)."""
        response = await self._client.post(f"{self._base_url}/freight-offers/search", json=payload)
        response.raise_for_status()
        return cast("dict[str, Any]", response.json())

    async def fetch_details(self, ids: list[str]) -> dict[str, Any]:
        """GET /freight-offers?ids=a,b,c — те же офферы с контактом/компанией."""
        if not ids:
            return {"payload": []}
        # id TimoCom — URL-safe токены, литеральные запятые кодировать нечего.
        url = f"{self._base_url}/freight-offers?ids={','.join(ids)}"
        response = await self._client.get(url)
        response.raise_for_status()
        return cast("dict[str, Any]", response.json())

    async def aclose(self) -> None:
        await self._client.aclose()
