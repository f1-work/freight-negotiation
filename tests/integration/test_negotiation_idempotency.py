"""Повторная доставка `MessageAddedToThread` не плодит анализ/ответ.

Гард по `message_id` срабатывает до LLM-вызова: второй прогон того же события —
no-op (analyzer.calls остаётся 1, один анализ, один OUTBOUND).
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.negotiation.analyze import AnalyzeIncomingUseCase
from app.platform.config import Settings
from app.platform.db.engine import create_session_factory, session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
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


async def test_redelivery_is_idempotent(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    settings: Settings,
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    activate_offer(offer)  # вывести из стартовой паузы (ADR-0016)
    thread.set_external_thread_id("gmail-T")
    inbound = Message(
        id=MessageId.generate(),
        text="Дайте 1100 EUR?",
        created_at=datetime(2026, 6, 4, 10, tzinfo=UTC),
        direction=MessageDirection.INBOUND,
        external_ref=ExternalMessageRef(MessageSource.EMAIL, "gmail-in-1"),
    )
    thread.add_message(inbound)
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)

    analyzer = FakeNegotiationAnalyzer(
        status=AnalysisVerdict.PRICE_NEGOTIATION,
        suggested_reply="Готовы обсудить 1150 EUR.",
        confidence=0.9,
    )
    use_case = AnalyzeIncomingUseCase(sf, analyzer, settings)
    event = MessageAddedToThread(thread_id=thread.id, message_id=inbound.id)

    await use_case(event)
    await use_case(event)  # передоставка

    assert analyzer.calls == 1
    async with session_scope(sf) as session:
        reloaded = await SqlAlchemyThreadRepository(session).get(thread.id)
    assert reloaded is not None
    assert len(reloaded.analyses) == 1
    assert len([m for m in reloaded.messages if m.direction == MessageDirection.OUTBOUND]) == 1
