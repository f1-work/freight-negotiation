"""Вывод анализа в Telegram-топик System.

`NegotiationAnalysisAdded` → компактная сводка (статус + summary) в заданный
топик, без тела ответа. Для `unclear`/низкой уверенности — пометка «нужен человек».
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.platform.db.engine import create_session_factory, session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from app.telegram.handlers.analysis_added import SystemAnalysisPoster
from domain.entities import Message, NegotiationAnalysis
from domain.events import NegotiationAnalysisAdded
from domain.services import create_offer
from domain.value_objects import (
    AnalysisVerdict,
    ExternalMessageRef,
    MessageDirection,
    MessageId,
    MessageSource,
    NegotiationAnalysisId,
    NegotiationPrice,
)
from tests._builders import make_offer_kwargs
from tests._fakes.telegram import FakeBot

SYSTEM_TOPIC = 42


async def _seed_analysis(
    sf,
    *,
    status: AnalysisVerdict,
    summary: str,
    suggested_reply: str,
    confidence: float,
) -> NegotiationAnalysisAdded:
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    inbound = Message(
        id=MessageId.generate(),
        text="входящее",
        created_at=datetime(2026, 6, 4, 10, tzinfo=UTC),
        direction=MessageDirection.INBOUND,
        external_ref=ExternalMessageRef(MessageSource.EMAIL, "gmail-in"),
    )
    thread.add_message(inbound)
    analysis = NegotiationAnalysis(
        id=NegotiationAnalysisId.generate(),
        message_id=inbound.id,
        status=status,
        clean_reply="",
        summary=summary,
        customer_intent="",
        price=NegotiationPrice(),
        requested_info=[],
        important_facts=[],
        suggested_reply=suggested_reply,
        confidence=confidence,
        created_at=datetime(2026, 6, 4, 11, tzinfo=UTC),
    )
    thread.add_analysis(analysis)
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)
    return NegotiationAnalysisAdded(thread_id=thread.id, analysis_id=analysis.id, status=status)


async def test_posts_compact_summary_without_reply_body(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    event = await _seed_analysis(
        sf,
        status=AnalysisVerdict.PRICE_NEGOTIATION,
        summary="Клиент торгуется по цене",
        suggested_reply="СЕКРЕТНОЕ ТЕЛО ОТВЕТА",
        confidence=0.9,
    )
    bot = FakeBot(name="system")
    poster = SystemAnalysisPoster(sf, bot, topic_id=SYSTEM_TOPIC, confidence_threshold=0.7)
    await poster(event)

    assert len(bot.sent) == 1
    sent = bot.sent[0]
    assert sent.message_thread_id == SYSTEM_TOPIC
    assert "price_negotiation" in sent.text
    assert "Клиент торгуется по цене" in sent.text
    assert "СЕКРЕТНОЕ ТЕЛО ОТВЕТА" not in sent.text  # тело ответа не выводим
    assert "нужен человек" not in sent.text


async def test_unclear_gets_human_note(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    event = await _seed_analysis(
        sf,
        status=AnalysisVerdict.UNCLEAR,
        summary="Непонятно",
        suggested_reply="",
        confidence=0.2,
    )
    bot = FakeBot(name="system")
    poster = SystemAnalysisPoster(sf, bot, topic_id=SYSTEM_TOPIC, confidence_threshold=0.7)
    await poster(event)

    assert len(bot.sent) == 1
    assert "нужен человек" in bot.sent[0].text


async def test_skips_when_topic_not_configured(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    event = await _seed_analysis(
        sf,
        status=AnalysisVerdict.NEED_INFO,
        summary="Нужны данные",
        suggested_reply="Уточните дату",
        confidence=0.9,
    )
    bot = FakeBot(name="system")
    poster = SystemAnalysisPoster(sf, bot, topic_id=0, confidence_threshold=0.7)
    await poster(event)

    assert bot.sent == []  # топик не задан → мягкий skip
