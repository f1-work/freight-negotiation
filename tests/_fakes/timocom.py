"""Фейк TimoCom-клиента для тестов: отдаёт записанные sandbox-фикстуры.

Совпадает по интерфейсу с `app.timocom.client.TimocomClient`
(``search`` / ``fetch_details`` / ``aclose``). ``fetch_details`` фильтрует
записанные details по запрошенным ids — как реальный API (вернёт детали только
для тех ids, что существуют).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

_FIXTURES = Path(__file__).with_name("timocom_fixtures")


def load_fixture(name: str) -> dict[str, Any]:
    with (_FIXTURES / name).open(encoding="utf-8") as f:
        return cast("dict[str, Any]", json.load(f))


class FakeTimocomClient:
    def __init__(
        self,
        search_response: dict[str, Any],
        details_response: dict[str, Any],
    ) -> None:
        self._search = search_response
        self._details = details_response
        self.search_calls = 0
        self.details_calls: list[list[str]] = []

    @classmethod
    def from_fixtures(cls) -> FakeTimocomClient:
        return cls(load_fixture("search.json"), load_fixture("details.json"))

    async def search(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.search_calls += 1
        return self._search

    async def fetch_details(self, ids: list[str]) -> dict[str, Any]:
        self.details_calls.append(list(ids))
        wanted = set(ids)
        items = [d for d in self._details.get("payload", []) if d.get("id") in wanted]
        return {"payload": items}

    async def aclose(self) -> None:
        return None
