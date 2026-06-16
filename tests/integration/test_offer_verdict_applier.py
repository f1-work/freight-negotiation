"""`NegotiationAnalysisAdded` → применение вердикта к офферу (ADR-0014/0018).

`OfferVerdictApplier` грузит оффер по треду и применяет вердикт из события
(другой агрегат, своя транзакция): проекция `last_verdict` + lifecycle для
терминальных. Идемпотентно: повтор не плодит изменений. Опоздавший вердикт
не перезаписывает lifecycle, выставленный менеджером.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.negotiation.verdict import OfferVerdictApplier
from app.platform.db.engine import create_session_factory, session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from domain.aggregates import OfferContext, Thread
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
    OfferLifecycle,
)
from tests._builders import make_offer_kwargs


def _seed_thread(verdict: AnalysisVerdict) -> tuple[OfferContext, Thread, NegotiationAnalysis]:
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    inbound = Message(
        id=MessageId.generate(),
        text="Беру!",
        created_at=datetime(2026, 6, 4, 10, tzinfo=UTC),
        direction=MessageDirection.INBOUND,
        external_ref=ExternalMessageRef(MessageSource.EMAIL, "gmail-in-1"),
    )
    thread.add_message(inbound)
    analysis = NegotiationAnalysis(
        id=NegotiationAnalysisId.generate(),
        message_id=inbound.id,
        status=verdict,
        clean_reply="",
        summary="Клиент согласен",
        customer_intent="взять оффер",
        price=NegotiationPrice(),
        requested_info=[],
        important_facts=[],
        suggested_reply="",
        confidence=0.95,
        created_at=datetime(2026, 6, 4, 11, tzinfo=UTC),
    )
    thread.add_analysis(analysis)
    return offer, thread, analysis


async def _save(sf: async_sessionmaker[AsyncSession], offer: OfferContext, thread: Thread) -> None:
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)


async def test_terminal_verdict_applied_from_analysis_event(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread, analysis = _seed_thread(AnalysisVerdict.ACCEPTED)
    await _save(sf, offer, thread)

    applier = OfferVerdictApplier(sf)
    event = NegotiationAnalysisAdded(
        thread_id=thread.id,
        analysis_id=analysis.id,
        status=AnalysisVerdict.ACCEPTED,
    )
    await applier(event)

    async with session_scope(sf) as session:
        reloaded = await OfferContextRepository(session).get_by_id(offer.id)
    assert reloaded is not None
    assert reloaded.last_verdict is AnalysisVerdict.ACCEPTED
    assert reloaded.lifecycle is OfferLifecycle.ACCEPTED


async def test_late_verdict_keeps_manager_lifecycle(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    """Менеджер уже завершил оффер (❌) — опоздавший анализ обновляет только проекцию."""
    sf = create_session_factory(db_engine)
    offer, thread, analysis = _seed_thread(AnalysisVerdict.ACCEPTED)
    offer.decline()  # вердикт менеджера до прихода события анализа
    await _save(sf, offer, thread)

    await OfferVerdictApplier(sf)(
        NegotiationAnalysisAdded(
            thread_id=thread.id,
            analysis_id=analysis.id,
            status=AnalysisVerdict.ACCEPTED,
        )
    )

    async with session_scope(sf) as session:
        reloaded = await OfferContextRepository(session).get_by_id(offer.id)
    assert reloaded is not None
    assert reloaded.lifecycle is OfferLifecycle.DECLINED  # вердикт менеджера цел
    assert reloaded.last_verdict is AnalysisVerdict.ACCEPTED  # проекция честная


async def test_superseded_analysis_does_not_apply(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    """Пока шёл анализ, приехало свежее входящее → устаревший вердикт оффер не двигает."""
    sf = create_session_factory(db_engine)
    offer, thread, analysis = _seed_thread(AnalysisVerdict.ACCEPTED)
    # Свежее входящее после проанализированного → анализ msg1 устарел.
    thread.add_message(
        Message(
            id=MessageId.generate(),
            text="Стоп, передумал",
            created_at=datetime(2026, 6, 4, 12, tzinfo=UTC),
            direction=MessageDirection.INBOUND,
            external_ref=ExternalMessageRef(MessageSource.EMAIL, "gmail-in-2"),
        )
    )
    await _save(sf, offer, thread)

    await OfferVerdictApplier(sf)(
        NegotiationAnalysisAdded(
            thread_id=thread.id,
            analysis_id=analysis.id,
            status=AnalysisVerdict.ACCEPTED,
        )
    )

    async with session_scope(sf) as session:
        reloaded = await OfferContextRepository(session).get_by_id(offer.id)
    assert reloaded is not None
    # Устаревший accepted НЕ закрыл оффер и не сдвинул проекцию.
    assert reloaded.lifecycle is OfferLifecycle.ACTIVE
    assert reloaded.last_verdict is None
