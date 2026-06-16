"""Callback ❌ Decline: DECLINED + Hold + закрытие топика (мягкое).

Реальный PostgreSQL (ADR-0009) + реальный Redis. Закрытие топика — на КНОПКЕ ❌; ошибка
закрытия (уже закрыт / нет прав) → warning, callback не падает; нет связи → close-skip.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.platform.db.engine import create_session_factory, session_scope
from app.platform.persistence.models import OutboxEventModel
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from app.telegram.links import TelegramLinkRepository
from app.telegram.updates import OfferControls
from domain.aggregates import OfferContext, Thread
from domain.services import create_offer
from domain.value_objects import OfferLifecycle
from tests._builders import activate_offer, make_offer_kwargs
from tests._fakes.telegram import FakeBot, FakeBotError

CHAT_ID = -1001234567890
SYSTEM_TOPIC = 555
OFFER_TOPIC = 777
STREAM = "test_verdict_events"


@dataclass
class FakeQuery:
    data: str | None
    message: object | None = None
    answers: list[str | None] = field(default_factory=list)

    async def answer(self, text: str | None = None, show_alert: bool = False) -> None:
        self.answers.append(text)


async def _seed(
    sf: async_sessionmaker[AsyncSession], *, with_link: bool = True
) -> tuple[OfferContext, Thread]:
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    activate_offer(offer)  # рабочий оффер: вердикт ставит Hold заново (ADR-0016)
    offer.pull_events()  # сев не должен попадать в outbox — ассерты считают события вердикта
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)
        if with_link:
            await TelegramLinkRepository(session).upsert(
                thread_id=thread.id,
                offer_id=offer.id,
                chat_id=CHAT_ID,
                title="t",
                message_thread_id=OFFER_TOPIC,
                card_message_id=None,
            )
    return offer, thread


def _controls(sf: async_sessionmaker[AsyncSession], bot: FakeBot, redis: Redis) -> OfferControls:
    return OfferControls(
        chat_id=CHAT_ID,
        system_topic_id=SYSTEM_TOPIC,
        session_factory=sf,
        redis=redis,
        system_bot=bot,
        event_stream=STREAM,
        lock_ttl=45,
    )


async def _count(sf: async_sessionmaker[AsyncSession], event_type: str) -> int:
    async with session_scope(sf) as session:
        rows = (
            await session.execute(
                select(OutboxEventModel.id).where(OutboxEventModel.event_type == event_type)
            )
        ).all()
    return len(rows)


async def test_decline_sets_status_hold_and_closes_topic(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    redis_client: Redis,
) -> None:
    sf = create_session_factory(db_engine)
    offer, _thread = await _seed(sf)
    bot = FakeBot("system")
    controls = _controls(sf, bot, redis_client)

    await controls.on_callback(FakeQuery(data=f"decline:{offer.id.value}"))

    async with session_scope(sf) as session:
        reloaded = await OfferContextRepository(session).get_by_id(offer.id)
    assert reloaded is not None
    assert reloaded.lifecycle is OfferLifecycle.DECLINED
    assert reloaded.on_hold is True
    assert bot.closed_topics == [OFFER_TOPIC]  # закрыт, НЕ удалён
    assert bot.deleted_topics == []
    assert await _count(sf, "OfferLifecycleChanged") == 1
    assert await _count(sf, "OfferContextHoldChanged") == 1


async def test_decline_close_failure_is_soft(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    redis_client: Redis,
) -> None:
    sf = create_session_factory(db_engine)
    offer, _thread = await _seed(sf)
    bot = FakeBot("system")
    bot.close_topic_raises = FakeBotError("topic already closed")  # уже закрыт / нет прав
    query = FakeQuery(data=f"decline:{offer.id.value}")

    await _controls(sf, bot, redis_client).on_callback(query)  # не падает

    async with session_scope(sf) as session:
        reloaded = await OfferContextRepository(session).get_by_id(offer.id)
    assert reloaded is not None and reloaded.lifecycle is OfferLifecycle.DECLINED
    assert query.answers == [None]  # callback закрыт штатно, несмотря на сбой закрытия


async def test_decline_without_link_skips_close(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    redis_client: Redis,
) -> None:
    sf = create_session_factory(db_engine)
    offer, _thread = await _seed(sf, with_link=False)
    bot = FakeBot("system")

    await _controls(sf, bot, redis_client).on_callback(FakeQuery(data=f"decline:{offer.id.value}"))

    async with session_scope(sf) as session:
        reloaded = await OfferContextRepository(session).get_by_id(offer.id)
    assert reloaded is not None and reloaded.lifecycle is OfferLifecycle.DECLINED
    assert bot.closed_topics == []  # нет связи → закрывать нечего
