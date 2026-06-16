"""`ManualRunUseCase`: ручной анализ ✉️ без гейта, паритет с входящим, дабл-сенд.

Реальный PostgreSQL (ADR-0009) + реальный Redis (замок). LLM подменён фейком.
"""

from __future__ import annotations

from datetime import UTC, datetime

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.negotiation.analyze import AnalyzeIncomingUseCase
from app.negotiation.events import manual_analysis_lock_key
from app.negotiation.manual import ManualRunUseCase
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
    TimocomId,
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


async def _seed(
    sf: async_sessionmaker[AsyncSession],
    *,
    on_hold: bool,
    ext: str,
) -> tuple[OfferContext, Thread, Message]:
    offer, thread = create_offer(  # type: ignore[arg-type]
        **make_offer_kwargs(timocom_id=TimocomId(f"TC-{ext}"))
    )
    if not on_hold:
        activate_offer(offer)  # вывести из стартовой паузы (ADR-0016); иначе рождён на ней
    thread.set_external_thread_id(f"gmail-{ext}")
    inbound = _inbound("Дайте 1100 EUR?", f"gmail-in-{ext}")
    thread.add_message(inbound)
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)
    return offer, thread, inbound


def _analyzer() -> FakeNegotiationAnalyzer:
    return FakeNegotiationAnalyzer(
        status=AnalysisVerdict.PRICE_NEGOTIATION,
        suggested_reply="Готовы обсудить 1150 EUR.",
        confidence=0.9,
    )


async def test_manual_runs_on_held_offer_and_keeps_hold(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    redis_client: Redis,
    settings: Settings,
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread, inbound = await _seed(sf, on_hold=True, ext="m1")
    # Замок занят (как поставил бы callback-хендлер ДО XADD).
    lock = manual_analysis_lock_key(thread.id)
    await redis_client.set(lock, "1", ex=settings.manual_analysis_lock_ttl)

    analyzer = _analyzer()
    manual = ManualRunUseCase(sf, analyzer, settings, redis_client)
    await manual.on_requested({"thread_id": str(thread.id.value), "occurred_at": ""})

    assert analyzer.calls == 1
    async with session_scope(sf) as session:
        reloaded = await SqlAlchemyThreadRepository(session).get(thread.id)
        offer2 = await OfferContextRepository(session).get_by_id(offer.id)
    assert reloaded is not None
    assert len(reloaded.analyses) == 1
    assert reloaded.analyses[0].message_id == inbound.id
    outbound = [m for m in reloaded.messages if m.direction == MessageDirection.OUTBOUND]
    assert len(outbound) == 1
    assert outbound[0].text == "Готовы обсудить 1150 EUR."
    # ✉️ Hold НЕ снимает.
    assert offer2 is not None and offer2.on_hold is True
    # Замок снят по завершении.
    assert await redis_client.exists(lock) == 0


async def test_manual_double_run_yields_single_reply(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    redis_client: Redis,
    settings: Settings,
) -> None:
    sf = create_session_factory(db_engine)
    _offer, thread, _inbound = await _seed(sf, on_hold=False, ext="m2")
    manual = ManualRunUseCase(sf, _analyzer(), settings, redis_client)

    payload = {"thread_id": str(thread.id.value), "occurred_at": ""}
    await manual.on_requested(payload)
    await manual.on_requested(payload)  # повтор/редоставка

    async with session_scope(sf) as session:
        reloaded = await SqlAlchemyThreadRepository(session).get(thread.id)
    assert reloaded is not None
    # Последнее входящее уже проанализировано → второй прогон no-op: ≤1 ответ.
    assert len(reloaded.analyses) == 1
    outbound = [m for m in reloaded.messages if m.direction == MessageDirection.OUTBOUND]
    assert len(outbound) == 1


async def test_incoming_and_manual_share_core(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    redis_client: Redis,
    settings: Settings,
) -> None:
    """Паритет: тот же общий core → одинаковый persist (анализ + ответ)."""
    sf = create_session_factory(db_engine)

    _off_in, thr_in, inb_in = await _seed(sf, on_hold=False, ext="par-in")
    await AnalyzeIncomingUseCase(sf, _analyzer(), settings)(
        MessageAddedToThread(thread_id=thr_in.id, message_id=inb_in.id)
    )

    _off_m, thr_m, _inb_m = await _seed(sf, on_hold=False, ext="par-man")
    await ManualRunUseCase(sf, _analyzer(), settings, redis_client).on_requested(
        {"thread_id": str(thr_m.id.value), "occurred_at": ""}
    )

    async with session_scope(sf) as session:
        a_in = await SqlAlchemyThreadRepository(session).get(thr_in.id)
        a_man = await SqlAlchemyThreadRepository(session).get(thr_m.id)
    assert a_in is not None and a_man is not None
    assert a_in.analyses[0].status == a_man.analyses[0].status
    in_reply = [m for m in a_in.messages if m.direction == MessageDirection.OUTBOUND]
    man_reply = [m for m in a_man.messages if m.direction == MessageDirection.OUTBOUND]
    assert [m.text for m in in_reply] == [m.text for m in man_reply]
