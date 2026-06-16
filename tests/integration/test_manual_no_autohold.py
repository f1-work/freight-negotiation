"""Симметрия ✉️: ручной запуск на trigger-статусе отвечает и НЕ паузится (ADR-0014).

Реальный PostgreSQL (ADR-0009) + Redis. В отличие от входящего пути (см.
test_auto_hold_incoming), ручной ✉️ (`trigger="manual"`) НЕ подавляет ответ и НЕ
применяет авто-Hold даже на `PRICE_REJECTED` — ответ уходит, оффер не самопаузится.
"""

from __future__ import annotations

from datetime import UTC, datetime

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.negotiation.events import manual_analysis_lock_key
from app.negotiation.manual import ManualRunUseCase
from app.platform.config import Settings
from app.platform.db.engine import create_session_factory, session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from domain.aggregates import OfferContext, Thread
from domain.entities import Message
from domain.services import create_offer
from domain.value_objects import (
    AnalysisVerdict,
    ExternalMessageRef,
    MessageDirection,
    MessageId,
    MessageSource,
)
from tests._builders import activate_offer, make_offer_kwargs
from tests._fakes.llm import FakeNegotiationAnalyzer


async def _seed(sf: async_sessionmaker[AsyncSession]) -> tuple[OfferContext, Thread, Message]:
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    activate_offer(offer)  # вывести из стартовой паузы (ADR-0016)
    thread.set_external_thread_id("gmail-man-trig")
    inbound = Message(
        id=MessageId.generate(),
        text="Дорого, не пойдёт.",
        created_at=datetime(2026, 6, 4, 10, tzinfo=UTC),
        direction=MessageDirection.INBOUND,
        external_ref=ExternalMessageRef(MessageSource.EMAIL, "gmail-in-man-trig"),
    )
    thread.add_message(inbound)
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)
    return offer, thread, inbound


async def test_manual_on_trigger_status_replies_and_does_not_autohold(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    redis_client: Redis,
    settings: Settings,
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread, _inbound = await _seed(sf)
    # Замок занят (как поставил бы callback ✉️ ДО XADD).
    await redis_client.set(
        manual_analysis_lock_key(thread.id), "1", ex=settings.manual_analysis_lock_ttl
    )

    analyzer = FakeNegotiationAnalyzer(
        status=AnalysisVerdict.PRICE_REJECTED,  # тот же trigger-статус, что паузит входящий путь
        suggested_reply="Можем уступить.",
        confidence=0.9,
    )
    manual = ManualRunUseCase(sf, analyzer, settings, redis_client)
    await manual.on_requested({"thread_id": str(thread.id.value), "occurred_at": ""})

    assert analyzer.calls == 1
    async with session_scope(sf) as session:
        offer2 = await OfferContextRepository(session).get_by_id(offer.id)
        thr = await SqlAlchemyThreadRepository(session).get(thread.id)
    assert thr is not None
    # Ответ УШЁЛ (manual не подавляет на trigger-статусе).
    outbound = [m for m in thr.messages if m.direction == MessageDirection.OUTBOUND]
    assert len(outbound) == 1
    # И оффер НЕ встал на паузу авто-Hold'ом (incoming-only).
    assert offer2 is not None and offer2.on_hold is False
