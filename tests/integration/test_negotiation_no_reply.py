"""Терминальные/служебные статусы и низкая уверенность → без авто-ответа.

Анализ фиксируется всегда, но OUTBOUND-сообщение не создаётся.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.negotiation.analyze import AnalyzeIncomingUseCase
from app.platform.config import Settings
from app.platform.db.engine import create_session_factory, session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from domain.aggregates import Thread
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


async def _seed(sf) -> tuple[Thread, MessageId]:
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    activate_offer(offer)  # вывести из стартовой паузы (ADR-0016)
    thread.set_external_thread_id("gmail-T")
    inbound = Message(
        id=MessageId.generate(),
        text="входящее",
        created_at=datetime(2026, 6, 4, 10, tzinfo=UTC),
        direction=MessageDirection.INBOUND,
        external_ref=ExternalMessageRef(MessageSource.EMAIL, "gmail-in-1"),
    )
    thread.add_message(inbound)
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)
    return thread, inbound.id


@pytest.mark.parametrize(
    "status",
    [
        AnalysisVerdict.ACCEPTED,
        AnalysisVerdict.DECLINED,
        AnalysisVerdict.IRRELEVANT,
        AnalysisVerdict.AUTO_REPLY,
        AnalysisVerdict.UNCLEAR,
    ],
)
async def test_terminal_or_service_status_no_reply(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    settings: Settings,
    status: AnalysisVerdict,
) -> None:
    sf = create_session_factory(db_engine)
    thread, inbound_id = await _seed(sf)

    analyzer = FakeNegotiationAnalyzer(status=status, suggested_reply="ответ есть", confidence=0.95)
    await AnalyzeIncomingUseCase(sf, analyzer, settings)(
        MessageAddedToThread(thread_id=thread.id, message_id=inbound_id)
    )

    async with session_scope(sf) as session:
        reloaded = await SqlAlchemyThreadRepository(session).get(thread.id)
    assert reloaded is not None
    assert len(reloaded.analyses) == 1  # анализ фиксируется всегда
    assert [m for m in reloaded.messages if m.direction == MessageDirection.OUTBOUND] == []


async def test_low_confidence_no_reply(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    settings: Settings,
) -> None:
    sf = create_session_factory(db_engine)
    thread, inbound_id = await _seed(sf)

    analyzer = FakeNegotiationAnalyzer(
        status=AnalysisVerdict.PRICE_NEGOTIATION, suggested_reply="ответ", confidence=0.5
    )
    await AnalyzeIncomingUseCase(sf, analyzer, settings)(
        MessageAddedToThread(thread_id=thread.id, message_id=inbound_id)
    )

    async with session_scope(sf) as session:
        reloaded = await SqlAlchemyThreadRepository(session).get(thread.id)
    assert reloaded is not None
    assert [m for m in reloaded.messages if m.direction == MessageDirection.OUTBOUND] == []
