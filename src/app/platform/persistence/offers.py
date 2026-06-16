"""SQLAlchemy-репозиторий для агрегата ``OfferContext``.

Репозиторий НЕ открывает свою сессию — её владеет вызывающая сторона
(обычно use case) и передаёт сюда. Это позволяет коммитить агрегат,
outbox-события и любые другие записи адаптеров в одной транзакции (ADR-0002).

Write-пути (цикл «load → mutate → save») загружают агрегат через
``get_by_id(..., for_update=True)`` — row-lock сериализует конкурентных
писателей оффера (ADR-0017). Чистые чтения лок не берут.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.platform.events.serializers import event_to_outbox_row
from app.platform.persistence.mappers import (
    offer_context_from_row,
    offer_context_to_row,
)
from app.platform.persistence.models import (
    OfferContextModel,
    OutboxEventModel,
    ThreadModel,
)
from domain.aggregates import OfferContext
from domain.value_objects import OfferId, ThreadId, TimocomId


class OfferContextRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(
        self,
        offer_id: OfferId,
        *,
        for_update: bool = False,
    ) -> OfferContext | None:
        """Загружает оффер; не найден — None.

        ``for_update=True`` берёт row-lock до конца транзакции (``SELECT ...
        FOR UPDATE``): конкурентный writer ждёт коммита и перечитывает уже
        обновлённую строку — lost update исключён (ADR-0017). Обязателен на
        write-путях; ``save()`` пишет ВСЕ колонки, поэтому запись из
        незалоченного чтения может молча откатить чужое изменение.
        """
        stmt = select(OfferContextModel).where(OfferContextModel.id == offer_id.value)
        if for_update:
            stmt = stmt.with_for_update()
        result = await self._session.execute(stmt)
        row = result.scalar_one_or_none()
        if row is None:
            return None
        thread_id = await self._load_thread_id(offer_id)
        return offer_context_from_row(row, thread_id)

    async def get_by_timocom_id(
        self,
        timocom_id: TimocomId,
    ) -> OfferContext | None:
        """Загружает оффер по внешнему ключу Timocom; не найден — None."""
        result = await self._session.execute(
            select(OfferContextModel).where(OfferContextModel.timocom_id == timocom_id.value)
        )
        row = result.scalar_one_or_none()
        if row is None:
            return None
        thread_id = await self._load_thread_id(OfferId(value=row.id))
        return offer_context_from_row(row, thread_id)

    async def save(self, offer: OfferContext) -> None:
        """UPSERT агрегата и запись доменных событий в outbox.

        Обе записи идут в текущей транзакции сессии — коммитит вызывающая
        сторона (ADR-0006).
        """
        row_data = offer_context_to_row(offer)

        # ``timocom_id`` — естественный ключ; перезаписывать его при
        # конфликте по PK не нужно (это всё равно был бы re-insert).
        # Прямой SQL обходит ORM-овский ``onupdate``, поэтому ``updated_at``
        # выставляем явно.
        update_columns: dict[str, object] = {
            k: v for k, v in row_data.items() if k not in ("id", "timocom_id")
        }
        update_columns["updated_at"] = func.now()

        stmt = pg_insert(OfferContextModel).values(**row_data)
        stmt = stmt.on_conflict_do_update(
            index_elements=["id"],
            set_=update_columns,
        )
        await self._session.execute(stmt)

        events = offer.pull_events()
        for event in events:
            event_type, payload = event_to_outbox_row(event)
            self._session.add(OutboxEventModel(event_type=event_type, payload=payload))

    async def _load_thread_id(self, offer_id: OfferId) -> ThreadId | None:
        result = await self._session.execute(
            select(ThreadModel.id).where(ThreadModel.offer_id == offer_id.value)
        )
        value = result.scalar_one_or_none()
        return ThreadId(value=value) if value is not None else None
