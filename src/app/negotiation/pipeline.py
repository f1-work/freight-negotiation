"""Общее ядро петли: «анализ треда + persist анализа и (по политике) ответа».

LLM-вызов идёт ВНЕ транзакции БД (медленный, недетерминированный); запись анализа и
(по политике) OUTBOUND-ответа — одним `Thread.save` (атомарно эмитит
`NegotiationAnalysisAdded` и, опц., `MessageAddedToThread` OUTBOUND).

На входящем пути `on_hold` перечитывается в транзакции persist: гейт на триггере
проходит ДО LLM-вызова, и пауза, взятая менеджером в этом окне (секунды), без
перечитки не остановила бы авто-ответ цикла. Анализ при этом сохраняется — Hold
гасит письмо, а не знание (ADR-0013). Окно гонки сужается до миллисекунд
транзакции; row-lock оффера делает перечитку точкой сериализации (ADR-0017).
"""

from __future__ import annotations

from datetime import UTC, datetime

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.negotiation.policy import SendDecision, should_send_reply
from app.platform.config import Settings
from app.platform.db.engine import session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from domain.aggregates import OfferContext, Thread
from domain.entities import Message, NegotiationAnalysis
from domain.ports import NegotiationAnalyzer
from domain.value_objects import AnalysisVerdict, MessageId, ThreadId


class NegotiationPipeline:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        analyzer: NegotiationAnalyzer,
        settings: Settings,
    ) -> None:
        self._session_factory = session_factory
        self._analyzer = analyzer
        self._settings = settings
        self._log = structlog.get_logger(__name__)

    async def analyze_and_persist(
        self,
        thread: Thread,
        offer: OfferContext,
        message_id: MessageId,
        *,
        trigger: str,
    ) -> AnalysisVerdict | None:
        """LLM-анализ треда (вне транзакции) + persist анализа/ответа. Возвращает вердикт
        применённого анализа (или `None`, если анализ не записан в этом цикле — тред
        исчез или уже проанализирован). Вердикт нужен входящему пути для авто-Hold.
        `trigger` — `incoming` (гейт+re-check) | `manual` (без них; лог + send-policy).
        """
        analysis = await self._analyzer.analyze(thread, offer, datetime.now(tz=UTC).date())
        decision = await self._persist(thread.id, message_id, analysis, trigger=trigger)
        self._log.info(
            "negotiation.analyze.done",
            thread_id=str(thread.id),
            message_id=str(message_id),
            status=analysis.status.value,
            confidence=round(analysis.confidence, 3),
            reply_sent=decision is SendDecision.SENT,
            reason=decision.value if decision is not None else None,
            trigger=trigger,
        )
        return analysis.status if decision is not None else None

    async def _persist(
        self,
        thread_id: ThreadId,
        message_id: MessageId,
        analysis: NegotiationAnalysis,
        *,
        trigger: str,
    ) -> SendDecision | None:
        """Записывает анализ и (по политике) OUTBOUND-ответ. `None` — анализ в этом
        цикле не записан (тред исчез или уже проанализирован)."""
        async with session_scope(self._session_factory) as session:
            repo = SqlAlchemyThreadRepository(session)
            thread = await repo.get(thread_id)
            if thread is None:
                return None
            # Повторная проверка идемпотентности (гонка между потребителями / редоставка).
            if any(a.message_id == message_id for a in thread.analyses):
                return None

            # Re-check Hold (входящий путь): пауза, взятая менеджером во время
            # LLM-вызова, должна погасить авто-ответ этого цикла. Row-lock делает
            # перечитку точкой сериализации (ADR-0013/0017).
            offer_on_hold = False
            if trigger == "incoming":
                offer = await OfferContextRepository(session).get_by_id(
                    thread.offer_id, for_update=True
                )
                offer_on_hold = offer is not None and offer.on_hold

            # Re-check свежести: пока шёл LLM-вызов, в тред мог приехать более
            # свежий входящий (приём email — другой процесс). Гейт свежести в
            # `AnalyzeIncomingUseCase` отработал ДО LLM в отдельной транзакции;
            # здесь — тот же send-time re-check, что и для Hold (ADR-0013).
            latest = thread.last_inbound()
            is_latest_inbound = latest is not None and latest.id == message_id

            thread.add_analysis(analysis)
            decision = should_send_reply(
                status=analysis.status,
                suggested_reply=analysis.suggested_reply,
                confidence=analysis.confidence,
                threshold=self._settings.negotiation_confidence_threshold,
                offer_on_hold=offer_on_hold,
                is_latest_inbound=is_latest_inbound,
                suppress_hold_triggers=(trigger == "incoming"),
            )
            if decision is SendDecision.SENT:
                thread.add_message(
                    Message.create_outbound(
                        message_id=MessageId.generate(),
                        text=analysis.suggested_reply,
                        created_at=datetime.now(tz=UTC),
                    )
                )

            await repo.save(thread)
            return decision
