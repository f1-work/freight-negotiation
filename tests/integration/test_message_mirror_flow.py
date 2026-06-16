"""Полный путь зеркалирования переписки: топик создаётся, затем сообщения
зеркалятся корректными ботами в порядке добавления (PG + Redis)."""

from __future__ import annotations

from datetime import UTC, datetime

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.platform.db.engine import create_session_factory, session_scope
from app.platform.events.consumer import StreamConsumer, wrap_domain_handlers
from app.platform.events.envelope import EventStreamPublisher
from app.platform.events.relay import OutboxRelay
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from app.telegram.handlers.message_added import MessageAddedHandler
from app.telegram.handlers.thread_created import ThreadCreatedHandler
from domain.entities import IncomingMessage, Message
from domain.services import create_offer
from domain.value_objects import MessageId, MessageSource
from tests._builders import make_offer_kwargs
from tests._fakes.telegram import FakeBot

CHAT_ID = -1001234567890
STREAM = "domain_events"
GROUP = "telegram_bot"


async def test_messages_mirror_in_order_by_correct_bots(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    redis_client: Redis,
) -> None:
    sf = create_session_factory(db_engine)

    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    inbound = Message.from_incoming(
        MessageId.generate(),
        IncomingMessage(
            source=MessageSource.TELEGRAM,
            external_message_id="ext-in-1",
            external_thread_id=None,
            text="Груз ещё актуален?",
            sent_at=datetime.now(tz=UTC),
        ),
    )
    outbound = Message.create_outbound(MessageId.generate(), "Да, 1200 EUR", datetime.now(tz=UTC))

    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)
    # Сообщения — отдельной транзакцией (created_at позже ThreadCreated).
    thread.add_message(inbound)
    thread.add_message(outbound)
    async with session_scope(sf) as session:
        await SqlAlchemyThreadRepository(session).save(thread)

    system, customer, manager = FakeBot("system"), FakeBot("customer"), FakeBot("manager")
    consumer = StreamConsumer(
        redis_client,
        stream=STREAM,
        group=GROUP,
        consumer_name="test",
        handlers=wrap_domain_handlers(
            {
                "ThreadCreated": ThreadCreatedHandler(sf, system, CHAT_ID),
                "MessageAddedToThread": MessageAddedHandler(
                    sf, customer_bot=customer, manager_bot=manager, chat_id=CHAT_ID
                ),
            }
        ),
    )
    await consumer.ensure_group()

    relay = OutboxRelay(sf, EventStreamPublisher(redis_client, STREAM), batch_size=50)
    await relay.run_once()
    await consumer.run_once()

    # Топик создан системным ботом.
    assert len(system.created_topics) == 1
    # INBOUND → customer, OUTBOUND → manager.
    assert [m.text for m in customer.sent] == ["Груз ещё актуален?"]
    assert [m.text for m in manager.sent] == ["Да, 1200 EUR"]
    # Оба — в один топик.
    topic = system.sent[0].message_thread_id
    assert customer.sent[0].message_thread_id == topic
    assert manager.sent[0].message_thread_id == topic
