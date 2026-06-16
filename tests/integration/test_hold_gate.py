"""Гейт `on_hold`: входящее на паузе НЕ анализируется, но остаётся в треде.

Реальный PostgreSQL (ADR-0009). Инвариант ADR-0013: гейт только на триггере анализа;
зеркалирование входящего от Hold не зависит (письмо видно).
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
from tests._builders import make_offer_kwargs
from tests._fakes.llm import FakeNegotiationAnalyzer


def _inbound(text: str, ext_id: str) -> Message:
    return Message(
        id=MessageId.generate(),
        text=text,
        created_at=datetime(2026, 6, 4, 10, tzinfo=UTC),
        direction=MessageDirection.INBOUND,
        external_ref=ExternalMessageRef(MessageSource.EMAIL, ext_id),
    )


async def test_on_hold_skips_analysis_but_keeps_message(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    settings: Settings,
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    offer.place_on_hold()
    thread.set_external_thread_id("gmail-H")
    inbound = _inbound("Дайте 1100 EUR?", "gmail-in-hold-1")
    thread.add_message(inbound)
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)

    analyzer = FakeNegotiationAnalyzer(
        status=AnalysisVerdict.PRICE_NEGOTIATION,
        suggested_reply="Готовы обсудить.",
        confidence=0.9,
    )
    use_case = AnalyzeIncomingUseCase(sf, analyzer, settings)
    await use_case(MessageAddedToThread(thread_id=thread.id, message_id=inbound.id))

    # Анализ не запускался (downstream — смена статуса, авто-ответ — не наступает).
    assert analyzer.calls == 0
    async with session_scope(sf) as session:
        reloaded = await SqlAlchemyThreadRepository(session).get(thread.id)
        offer2 = await OfferContextRepository(session).get_by_id(offer.id)
    assert reloaded is not None
    assert reloaded.analyses == []
    assert [m for m in reloaded.messages if m.direction == MessageDirection.OUTBOUND] == []
    # Входящее по-прежнему в треде (видимость не зависит от Hold).
    assert any(m.id == inbound.id for m in reloaded.messages)
    assert offer2 is not None and offer2.on_hold is True
