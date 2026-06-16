"""Авто-Hold входящего пути: trigger-статус → пауза + подавление ответа (ADR-0014).

Реальный PostgreSQL (ADR-0009), LLM — fake. Trigger-статус (`PRICE_REJECTED` и пр.):
оффер встаёт на Hold, авто-ответ этого цикла НЕ уходит, следующее входящее гейтится.
Рабочий статус (`PRICE_NEGOTIATION`): авто-цикл идёт, Hold не ставится.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.negotiation.analyze import AnalyzeIncomingUseCase
from app.platform.config import Settings
from app.platform.db.engine import create_session_factory, session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from domain.aggregates import OfferContext, Thread
from domain.entities import Message
from domain.events import MessageAddedToThread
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


def _inbound(ext_id: str) -> Message:
    return Message(
        id=MessageId.generate(),
        text="Дорого, не пойдёт.",
        created_at=datetime(2026, 6, 4, 10, tzinfo=UTC),
        direction=MessageDirection.INBOUND,
        external_ref=ExternalMessageRef(MessageSource.EMAIL, ext_id),
    )


async def _seed(
    sf: async_sessionmaker[AsyncSession], ext: str
) -> tuple[OfferContext, Thread, Message]:
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    activate_offer(offer)  # вывести из стартовой паузы (ADR-0016)
    thread.set_external_thread_id(f"gmail-{ext}")
    inbound = _inbound(f"gmail-in-{ext}")
    thread.add_message(inbound)
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)
    return offer, thread, inbound


async def test_trigger_status_auto_holds_suppresses_and_gates_next(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    settings: Settings,
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread, inbound = await _seed(sf, "trig")
    analyzer = FakeNegotiationAnalyzer(
        status=AnalysisVerdict.PRICE_REJECTED,
        suggested_reply="Можем уступить.",  # черновик есть, но подавляется (defense in depth)
        confidence=0.9,
    )
    use_case = AnalyzeIncomingUseCase(sf, analyzer, settings)
    await use_case(MessageAddedToThread(thread_id=thread.id, message_id=inbound.id))

    assert analyzer.calls == 1
    async with session_scope(sf) as session:
        offer2 = await OfferContextRepository(session).get_by_id(offer.id)
        thr = await SqlAlchemyThreadRepository(session).get(thread.id)
    assert offer2 is not None and offer2.on_hold is True  # авто-Hold
    assert thr is not None
    assert len(thr.analyses) == 1
    # Авто-ответ цикла подавлён — OUTBOUND-сообщения нет.
    assert [m for m in thr.messages if m.direction == MessageDirection.OUTBOUND] == []

    # Следующее входящее гейтится: анализатор больше не зовётся.
    second = _inbound("gmail-in-trig-2")
    async with session_scope(sf) as session:
        thr = await SqlAlchemyThreadRepository(session).get(thread.id)
        assert thr is not None
        thr.add_message(second)
        await SqlAlchemyThreadRepository(session).save(thr)
    await use_case(MessageAddedToThread(thread_id=thread.id, message_id=second.id))
    assert analyzer.calls == 1  # гейт on_hold — анализ не запущен


async def test_working_status_replies_without_hold(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    settings: Settings,
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread, inbound = await _seed(sf, "work")
    analyzer = FakeNegotiationAnalyzer(
        status=AnalysisVerdict.PRICE_NEGOTIATION,
        suggested_reply="Готовы обсудить 1150 EUR.",
        confidence=0.9,
    )
    await AnalyzeIncomingUseCase(sf, analyzer, settings)(
        MessageAddedToThread(thread_id=thread.id, message_id=inbound.id)
    )

    async with session_scope(sf) as session:
        offer2 = await OfferContextRepository(session).get_by_id(offer.id)
        thr = await SqlAlchemyThreadRepository(session).get(thread.id)
    assert offer2 is not None and offer2.on_hold is False  # рабочий статус — без Hold
    assert thr is not None
    outbound = [m for m in thr.messages if m.direction == MessageDirection.OUTBOUND]
    assert len(outbound) == 1  # авто-ответ ушёл
