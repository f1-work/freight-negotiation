"""Callback ✅ Accept: lifecycle ACCEPTED + Hold (два события), дабл-тап no-op.

Реальный PostgreSQL (ADR-0009) + реальный Redis. Бот — fake; UI-реакция (заголовок,
кнопка, лог, снятие ✅/❌) проверяется в тестах handler'ов, здесь — доменный эффект callback.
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
from tests._fakes.telegram import FakeBot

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


async def _seed(sf: async_sessionmaker[AsyncSession]) -> tuple[OfferContext, Thread]:
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    activate_offer(offer)  # рабочий оффер: вердикт ставит Hold заново (ADR-0016)
    offer.pull_events()  # сев не должен попадать в outbox — ассерты считают события вердикта
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)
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


async def test_accept_sets_status_and_hold_with_two_events(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    redis_client: Redis,
) -> None:
    sf = create_session_factory(db_engine)
    offer, _thread = await _seed(sf)
    controls = _controls(sf, FakeBot("system"), redis_client)

    await controls.on_callback(FakeQuery(data=f"accept:{offer.id.value}"))

    async with session_scope(sf) as session:
        reloaded = await OfferContextRepository(session).get_by_id(offer.id)
    assert reloaded is not None
    assert reloaded.lifecycle is OfferLifecycle.ACCEPTED
    assert reloaded.on_hold is True
    assert await _count(sf, "OfferLifecycleChanged") == 1
    assert await _count(sf, "OfferContextHoldChanged") == 1


async def test_accept_double_tap_is_noop(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    redis_client: Redis,
) -> None:
    sf = create_session_factory(db_engine)
    offer, _thread = await _seed(sf)
    controls = _controls(sf, FakeBot("system"), redis_client)

    await controls.on_callback(FakeQuery(data=f"accept:{offer.id.value}"))
    await controls.on_callback(FakeQuery(data=f"accept:{offer.id.value}"))  # повтор

    async with session_scope(sf) as session:
        reloaded = await OfferContextRepository(session).get_by_id(offer.id)
    assert reloaded is not None and reloaded.lifecycle is OfferLifecycle.ACCEPTED
    # Доменный no-op на равенстве: ровно один эффект, без вторых событий.
    assert await _count(sf, "OfferLifecycleChanged") == 1
    assert await _count(sf, "OfferContextHoldChanged") == 1
