"""`TimocomSyncService` — один тик синхронизации офферов из TimoCom.

Путь доменный: маппер → `create_offer` → репозитории → outbox. Даунстрим (релэй →
Redis Stream) уже существует и не меняется; потребители событий приедут позже.

Поток тика (`run_once`):
  1. `load_active()` → `SYNC_FALLBACK_FILTERS` при пустом хранилище.
  2. `build_payload` (штамповка maxResults/firstResult/верхней границы времени).
  3. `client.search` → список офферов (контакты пустые).
  4. Дедуп по `timocom_id` (`get_by_timocom_id`) — оставить только новые.
  5. Новых нет → лог и выход (без `fetch_details`).
  6. `client.fetch_details` → детали (контакт/компания); мапим из них.
  7. Каждый оффер — в СВОЁМ `session_scope`: `offer_repo.save` + `thread_repo.save`
     (пара 1:1 атомарна; грязный оффер не откатывает уже заведённые в тике).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.platform.db.engine import session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from app.timocom.filters import TimocomSearchFilterRepository
from app.timocom.mapper import TimocomOfferMapper
from domain.value_objects import TimocomId

# Fallback при пустом хранилище фильтра (далее фильтр задаётся через фронт).
# Широкий catch-all DE→DE без регионов и без типов кузова; диапазоны длины/веса
# широкие (1..100).
SYNC_FALLBACK_FILTERS: dict[str, Any] = {
    "startLocation": {
        "objectType": "postalCodeAreasArray",
        "postalCodeAreas": [{"country": "DE", "postalCodes": []}],
    },
    "destinationLocation": {
        "objectType": "postalCodeAreasArray",
        "postalCodeAreas": [{"country": "DE", "postalCodes": []}],
    },
    "lengthRange_m": {"inclusiveMinimum": 1, "inclusiveMaximum": 100},
    "weightRange_t": {"inclusiveMinimum": 1, "inclusiveMaximum": 100},
    "vehicleProperties": {"body": []},
}


class TimocomClientProtocol(Protocol):
    async def search(self, payload: dict[str, Any]) -> dict[str, Any]: ...
    async def fetch_details(self, ids: list[str]) -> dict[str, Any]: ...


@dataclass(frozen=True)
class SyncResult:
    fetched: int
    new: int
    created: int


def _now_utc_iso() -> str:
    return datetime.now(tz=UTC).isoformat()


def build_payload(filters: dict[str, Any], *, max_results: int) -> dict[str, Any]:
    """Штампует поля запроса search поверх сохранённого фильтра (v1 без листания)."""
    return {
        **filters,
        "maxResults": max_results,
        "firstResult": 0,
        "inclusiveRightUpperBoundDateTime": _now_utc_iso(),
    }


class TimocomSyncService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        client: TimocomClientProtocol,
        mapper: TimocomOfferMapper,
        *,
        max_results: int = 30,
    ) -> None:
        self._sf = session_factory
        self._client = client
        self._mapper = mapper
        self._max_results = max_results
        self._log = structlog.get_logger("timocom.sync")

    async def run_once(self) -> SyncResult:
        async with session_scope(self._sf) as session:
            filters = await TimocomSearchFilterRepository(session).load_active()
        payload = build_payload(filters or SYNC_FALLBACK_FILTERS, max_results=self._max_results)

        search = await self._client.search(payload)
        offers = search.get("payload") or []

        new = await self._select_new(offers)
        if not new:
            self._log.info("timocom.sync.done", fetched=len(offers), new=0, created=0)
            return SyncResult(fetched=len(offers), new=0, created=0)

        details = await self._client.fetch_details([o["id"] for o in new])
        detail_by_id = {d["id"]: d for d in (details.get("payload") or [])}

        created = 0
        for offer_json in new:
            tid = offer_json["id"]
            detail = detail_by_id.get(tid)
            if detail is None:
                # API не вернул деталей по этому id — пропускаем тик (не теряем навсегда).
                self._log.warning("timocom.sync.no_details", timocom_id=tid)
                continue
            offer, thread = self._mapper.to_offer(detail)
            async with session_scope(self._sf) as session:
                await OfferContextRepository(session).save(offer)
                await SqlAlchemyThreadRepository(session).save(thread)
            created += 1

        self._log.info("timocom.sync.done", fetched=len(offers), new=len(new), created=created)
        return SyncResult(fetched=len(offers), new=len(new), created=created)

    async def _select_new(self, offers: list[dict[str, Any]]) -> list[dict[str, Any]]:
        new: list[dict[str, Any]] = []
        async with session_scope(self._sf) as session:
            repo = OfferContextRepository(session)
            for offer in offers:
                oid = offer.get("id")
                if not oid:
                    continue
                if await repo.get_by_timocom_id(TimocomId(oid)) is None:
                    new.append(offer)
        return new
