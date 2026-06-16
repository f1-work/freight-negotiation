"""`AnalyzeIncomingUseCase` — петля входящего письма: триггер `MessageAddedToThread`.

Реагируем только на INBOUND-сообщение, которое является последним входящим треда
(свой OUTBOUND-ответ и устаревшие события — no-op; гасит петлю). **Гейт `on_hold`**:
если оффер на паузе — анализ пропускаем (downstream — авто-ответ — не наступает;
зеркалирование входящего — отдельный подписчик, Hold его не трогает). Второй рубеж
Hold — send-time re-check в `NegotiationPipeline._persist` (пауза, взятая в окне
LLM-вызова, гасит авто-ответ цикла; ADR-0013). Идемпотентность — по message_id
(до LLM-вызова). Авто-Hold выхода: вердикт «нужен менеджер» (`HOLD_TRIGGER`) ставит
оффер на паузу (ответ этого цикла уже подавлён send-policy; ADR-0014).
"""

from __future__ import annotations

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.negotiation.pipeline import NegotiationPipeline
from app.negotiation.policy import HOLD_TRIGGER
from app.platform.config import Settings
from app.platform.db.engine import session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from domain.aggregates import Thread
from domain.events import DomainEvent, MessageAddedToThread
from domain.ports import NegotiationAnalyzer
from domain.value_objects import MessageDirection, MessageId


class AnalyzeIncomingUseCase:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        analyzer: NegotiationAnalyzer,
        settings: Settings,
    ) -> None:
        self._session_factory = session_factory
        self._pipeline = NegotiationPipeline(session_factory, analyzer, settings)
        self._log = structlog.get_logger(__name__)

    async def __call__(self, event: DomainEvent) -> None:
        if not isinstance(event, MessageAddedToThread):
            return

        # --- Фаза 1: загрузка + гарды (короткий scope, без LLM) ---
        async with session_scope(self._session_factory) as session:
            thread = await SqlAlchemyThreadRepository(session).get(event.thread_id)
            if thread is None:
                return
            if not self._should_analyze(thread, event.message_id):
                return
            offer = await OfferContextRepository(session).get_by_id(thread.offer_id)
            if offer is None:
                self._log.info("negotiation.analyze.offer_missing", thread_id=str(event.thread_id))
                return
            if offer.on_hold:
                # Оффер на паузе: анализ «от письма» не запускаем (ADR-0013, гейт только
                # на триггере анализа). Письмо уже зазеркалено отдельным подписчиком.
                self._log.info("negotiation.analyze.on_hold", thread_id=str(event.thread_id))
                return

        # --- Фазы 2–3: общий core (LLM вне транзакции + persist) ---
        applied_status = await self._pipeline.analyze_and_persist(
            thread, offer, event.message_id, trigger="incoming"
        )

        # --- Фаза 4: авто-Hold ВХОДЯЩЕГО пути (ADR-0014) ---
        # Статус «нужен менеджер» → пауза (ответ этого цикла уже подавлён send-policy).
        # Только здесь (incoming-only): ручной ✉️ через ManualRunUseCase сюда не заходит,
        # поэтому НЕ самопаузится (симметрия гейту `on_hold`).
        if applied_status in HOLD_TRIGGER:
            async with session_scope(self._session_factory) as session:
                repo = OfferContextRepository(session)
                held = await repo.get_by_id(thread.offer_id, for_update=True)
                if held is not None:
                    held.place_on_hold()  # no-op если уже на паузе → без лишнего события
                    await repo.save(held)
            self._log.info(
                "negotiation.auto_hold",
                thread_id=str(event.thread_id),
                status=applied_status.value,
            )

    def _should_analyze(self, thread: Thread, message_id: MessageId) -> bool:
        message = thread.get_message_by_id(message_id)
        if message is None or message.direction != MessageDirection.INBOUND:
            return False
        latest = thread.last_inbound()
        if latest is None or latest.id != message_id:
            # Пришло более свежее входящее — его собственное событие проанализирует
            # актуальный тред; на устаревшее не реагируем.
            return False
        return not any(a.message_id == message_id for a in thread.analyses)
