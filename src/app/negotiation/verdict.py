"""`OfferVerdictApplier` — применение вердикта анализа к `OfferContext`.

Реагирует на `NegotiationAnalysisAdded`. `OfferContext` — ОТДЕЛЬНЫЙ агрегат от
`Thread`, поэтому меняется не в транзакции анализа, а здесь, своим
`session_scope` (eventual consistency между анализом и оффером). Идемпотентно:
`apply_verdict` — no-op при равенстве (события нет). Терминальный lifecycle
вердикт не трогает (опоздавший анализ не откатывает вердикт менеджера,
ADR-0014/0018) — но проекция `last_verdict` обновляется и на нём.

Устаревший вердикт не применяем: если анализ относится не к последнему входящему
треда (пока шёл LLM, приехало более свежее письмо — тот же случай, что
`SendDecision.SUPERSEDED` в send-policy), оффер по нему не двигаем, тем более не
закрываем терминальным вердиктом — актуальный вердикт применит событие свежего
входящего.
"""

from __future__ import annotations

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.platform.db.engine import session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from domain.events import DomainEvent, NegotiationAnalysisAdded


class OfferVerdictApplier:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self._log = structlog.get_logger(__name__)

    async def __call__(self, event: DomainEvent) -> None:
        if not isinstance(event, NegotiationAnalysisAdded):
            return

        async with session_scope(self._session_factory) as session:
            thread = await SqlAlchemyThreadRepository(session).get(event.thread_id)
            if thread is None:
                self._log.info("negotiation.verdict.thread_missing", thread_id=str(event.thread_id))
                return

            # Устаревший вердикт: анализ относится не к последнему входящему треда
            # (пока шёл анализ, приехало более свежее письмо). Не применяем — иначе
            # устаревший accepted/declined закрыл бы оффер по обогнавшему письму;
            # актуальный вердикт применит событие свежего входящего.
            analysis = next((a for a in thread.analyses if a.id == event.analysis_id), None)
            latest = thread.last_inbound()
            if analysis is None or latest is None or latest.id != analysis.message_id:
                self._log.info(
                    "negotiation.verdict.superseded",
                    thread_id=str(event.thread_id),
                    analysis_id=str(event.analysis_id),
                )
                return

            offer_repo = OfferContextRepository(session)
            offer = await offer_repo.get_by_id(thread.offer_id, for_update=True)
            if offer is None:
                self._log.info("negotiation.verdict.offer_missing", thread_id=str(event.thread_id))
                return

            offer.apply_verdict(event.status)
            await offer_repo.save(offer)
            lifecycle = offer.lifecycle

        self._log.info(
            "negotiation.verdict.applied",
            thread_id=str(event.thread_id),
            verdict=event.status.value,
            lifecycle=lifecycle.value,
        )
