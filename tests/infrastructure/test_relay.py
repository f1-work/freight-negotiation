"""Outbox-релэй на реальном PG + Redis (ADR-0008).

Успех: события публикуются в стрим и помечаются `sent_at`. Сбой публикации:
`sent_at` НЕ ставится — событие остаётся неотправленным и переретраится
(outbox — источник истины).
"""

from __future__ import annotations

from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.platform.db.engine import create_session_factory, session_scope
from app.platform.events.envelope import EventEnvelope, EventStreamPublisher
from app.platform.events.relay import OutboxRelay
from app.platform.persistence.models import OutboxEventModel
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from domain.services import create_offer
from tests._builders import make_offer_kwargs

STREAM = "domain_events"


class _FailingPublisher:
    async def publish(self, envelope: EventEnvelope) -> None:
        raise RuntimeError("redis недоступен")


async def _seed_two_events(sf: async_sessionmaker[AsyncSession]) -> None:
    """Создаёт оффер+тред → две outbox-строки (OfferContextCreated, ThreadCreated)."""
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)


async def test_relay_publishes_and_marks_sent(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    redis_client: Redis,
) -> None:
    sf = create_session_factory(db_engine)
    await _seed_two_events(sf)

    relay = OutboxRelay(sf, EventStreamPublisher(redis_client, STREAM), batch_size=50)
    dispatched = await relay.run_once()

    assert dispatched == 2
    assert await redis_client.xlen(STREAM) == 2

    unsent = (
        await db_session.execute(
            select(func.count())
            .select_from(OutboxEventModel)
            .where(OutboxEventModel.sent_at.is_(None))
        )
    ).scalar_one()
    assert unsent == 0


async def test_publish_failure_leaves_events_unsent(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    await _seed_two_events(sf)

    relay = OutboxRelay(sf, _FailingPublisher(), batch_size=50)  # type: ignore[arg-type]
    dispatched = await relay.run_once()

    assert dispatched == 0
    unsent = (
        await db_session.execute(
            select(func.count())
            .select_from(OutboxEventModel)
            .where(OutboxEventModel.sent_at.is_(None))
        )
    ).scalar_one()
    assert unsent == 2
