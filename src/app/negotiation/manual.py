"""`ManualRunUseCase` — потребитель `ManualAnalysisRequested` (RawHandler, ADR-0013).

Гоняет общую операцию «анализ + ответ по треду» (`NegotiationPipeline`) **БЕЗ** гейта
`on_hold` и без оглядки на статус: ручной триггер — не «от письма», работает вопреки
паузе. Hold НЕ снимает (`on hold + ✉️ → статус сдвинулся, пауза осталась`).

Идемпотентность — Redis-замок `manual_analysis:<thread_id>` (его берёт callback-хендлер
ДО `XADD`). Снимаем замок ЗДЕСЬ на любом пути (`finally`); при сбое процесса до снятия —
барьер освобождается по TTL (кнопка не виснет). Последнее входящее уже проанализировано →
no-op (нечего «дожимать» без нового письма; заодно дополнительный слой от дабл-сенда).
"""

from __future__ import annotations

from typing import Any

import structlog
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.negotiation.events import (
    EVT_MANUAL_ANALYSIS_REQUESTED,
    manual_analysis_lock_key,
)
from app.negotiation.pipeline import NegotiationPipeline
from app.platform.config import Settings
from app.platform.db.engine import session_scope
from app.platform.events.consumer import RawHandler
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from domain.ports import NegotiationAnalyzer
from domain.value_objects import ThreadId


class ManualRunUseCase:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        analyzer: NegotiationAnalyzer,
        settings: Settings,
        redis: Redis,
    ) -> None:
        self._session_factory = session_factory
        self._pipeline = NegotiationPipeline(session_factory, analyzer, settings)
        self._redis = redis
        self._log = structlog.get_logger(__name__)

    def registry(self) -> dict[str, RawHandler]:
        return {EVT_MANUAL_ANALYSIS_REQUESTED: self.on_requested}

    async def on_requested(self, payload: dict[str, Any]) -> None:
        thread_id = ThreadId.from_string(payload["thread_id"])
        try:
            await self._run(thread_id)
        finally:
            # Снятие замка на ЛЮБОМ пути (успех/ранний выход/исключение). Падение
            # процесса до сюда — барьер освободит TTL (ADR-0013).
            await self._redis.delete(manual_analysis_lock_key(thread_id))

    async def _run(self, thread_id: ThreadId) -> None:
        async with session_scope(self._session_factory) as session:
            thread = await SqlAlchemyThreadRepository(session).get(thread_id)
            if thread is None:
                self._log.info("negotiation.manual.thread_missing", thread_id=str(thread_id))
                return
            target = thread.last_inbound()
            if target is None:
                self._log.info("negotiation.manual.no_inbound", thread_id=str(thread_id))
                return
            if any(a.message_id == target.id for a in thread.analyses):
                # Последнее входящее уже проанализировано — повторно не гоним.
                self._log.info("negotiation.manual.already_analyzed", thread_id=str(thread_id))
                return
            offer = await OfferContextRepository(session).get_by_id(thread.offer_id)
            if offer is None:
                self._log.info("negotiation.manual.offer_missing", thread_id=str(thread_id))
                return

        # БЕЗ гейта on_hold (ручной запуск вопреки паузе/статусу); Hold не снимаем.
        # `trigger="manual"` → send-policy НЕ подавляет ответ на trigger-статусах, и сюда
        # НЕ заходит авто-Hold входящего пути (он в AnalyzeIncomingUseCase) → ✉️ всегда
        # отвечает и не самопаузится (симметрия гейту, ADR-0014). Статус игнорируем.
        await self._pipeline.analyze_and_persist(thread, offer, target.id, trigger="manual")
