"""Анализ входящего → анализ зафиксирован + создан OUTBOUND-ответ.

Входящее переговорное письмо в существующий тред → use-case добавляет
`NegotiationAnalysis` и (по политике) OUTBOUND `Message` с телом `suggested_reply`
одним `save`. LLM подменён фейковым `NegotiationAnalyzer`.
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


def _inbound(text: str, ext_id: str) -> Message:
    return Message(
        id=MessageId.generate(),
        text=text,
        created_at=datetime(2026, 6, 4, 10, tzinfo=UTC),
        direction=MessageDirection.INBOUND,
        external_ref=ExternalMessageRef(MessageSource.EMAIL, ext_id),
    )


async def test_inbound_negotiation_creates_analysis_and_reply(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    settings: Settings,
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    activate_offer(offer)  # вывести из стартовой паузы (ADR-0016)
    thread.set_external_thread_id("gmail-T")
    inbound = _inbound("Дайте 1100 EUR?", "gmail-in-1")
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
    await use_case(MessageAddedToThread(thread_id=thread.id, message_id=inbound.id))

    async with session_scope(sf) as session:
        reloaded = await SqlAlchemyThreadRepository(session).get(thread.id)
    assert reloaded is not None
    assert analyzer.calls == 1

    analyses = reloaded.analyses
    assert len(analyses) == 1
    assert analyses[0].status == AnalysisVerdict.PRICE_NEGOTIATION
    assert analyses[0].message_id == inbound.id

    outbound = [m for m in reloaded.messages if m.direction == MessageDirection.OUTBOUND]
    assert len(outbound) == 1
    assert outbound[0].text == "Готовы обсудить 1150 EUR."
    assert outbound[0].external_ref is None  # ref проставит отправка после подтверждения
