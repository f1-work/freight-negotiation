"""Полный путь: outbox → relay → Redis → consumer → handler (PG + Redis).

`ThreadCreated` материализуется в форумный топик + закреплённую карточку,
связь `telegram_links` чекпоинтит топик и карточку.
"""

from __future__ import annotations

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.platform.db.engine import create_session_factory, session_scope
from app.platform.events.consumer import StreamConsumer, wrap_domain_handlers
from app.platform.events.envelope import EventStreamPublisher
from app.platform.events.relay import OutboxRelay
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from app.telegram.handlers.thread_created import ThreadCreatedHandler
from app.telegram.links import TelegramLinkRepository
from domain.services import create_offer
from tests._builders import make_offer_kwargs
from tests._fakes.telegram import FakeBot

CHAT_ID = -1001234567890
STREAM = "domain_events"
GROUP = "telegram_bot"


async def test_thread_created_flows_to_topic_and_card(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    redis_client: Redis,
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)

    system = FakeBot("system")
    consumer = StreamConsumer(
        redis_client,
        stream=STREAM,
        group=GROUP,
        consumer_name="test",
        handlers=wrap_domain_handlers({"ThreadCreated": ThreadCreatedHandler(sf, system, CHAT_ID)}),
    )
    # Группа создаётся ДО публикации — иначе не увидит уже добавленные записи.
    await consumer.ensure_group()

    relay = OutboxRelay(sf, EventStreamPublisher(redis_client, STREAM), batch_size=50)
    published = await relay.run_once()
    assert published >= 2  # OfferContextCreated + ThreadCreated

    await consumer.run_once()

    assert len(system.created_topics) == 1
    assert len(system.sent) == 1
    assert len(system.pinned) == 1

    async with session_scope(sf) as session:
        link = await TelegramLinkRepository(session).get_by_thread_id(thread.id)
    assert link is not None
    assert link.message_thread_id is not None
    assert link.card_message_id is not None
