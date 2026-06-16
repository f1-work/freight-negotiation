"""Полный цикл welcome (PG + Redis, Gmail замокан).

Welcome — первое OUTBOUND-сообщение треда, конвейер общий с reply:
outbox → relay → стрим → email_core (ThreadCreated → OUTBOUND welcome в треде)
→ relay (MessageAddedToThread) → email_core (→ Requested, без Re:/in_reply_to)
→ email_outbound (send → Sent) → email_core (Sent → привязка ref + цепочки).
"""

from __future__ import annotations

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.email.core import EmailCoreHandlers
from app.email.outbound import OutboundHandler
from app.platform.config import Settings
from app.platform.db.engine import create_session_factory, session_scope
from app.platform.events.consumer import StreamConsumer
from app.platform.events.envelope import EventStreamPublisher
from app.platform.events.relay import OutboxRelay
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from domain.services import create_offer
from domain.value_objects import ExternalMessageRef, MessageDirection, MessageSource
from tests._builders import make_offer_kwargs
from tests._fakes.gmail import FakeGmailSender

STREAM = "domain_events"


async def test_welcome_full_cycle(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    redis_client: Redis,
    settings: Settings,
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)

    sender = FakeGmailSender(gmail_thread_id="gmail-T", gmail_message_id="gmail-M")
    core = EmailCoreHandlers(sf, redis_client, settings)
    outbound = OutboundHandler(redis_client, sender, settings, base_backoff=0)

    core_consumer = StreamConsumer(
        redis_client, stream=STREAM, group="email_core", consumer_name="t", handlers=core.registry()
    )
    outbound_consumer = StreamConsumer(
        redis_client,
        stream=STREAM,
        group="email_outbound",
        consumer_name="t",
        handlers=outbound.registry(),
    )
    await core_consumer.ensure_group()
    await outbound_consumer.ensure_group()

    relay = OutboxRelay(sf, EventStreamPublisher(redis_client, STREAM), batch_size=50)
    assert await relay.run_once() >= 2  # OfferContextCreated + ThreadCreated

    await core_consumer.run_once()  # ThreadCreated -> welcome OUTBOUND в треде

    async with session_scope(sf) as session:
        mid = await SqlAlchemyThreadRepository(session).get(thread.id)
    assert mid is not None
    mid_outbound = [m for m in mid.messages if m.direction == MessageDirection.OUTBOUND]
    assert len(mid_outbound) == 1
    assert mid_outbound[0].external_ref is None  # ещё не отправлено
    assert mid_outbound[0].text

    assert await relay.run_once() >= 1  # MessageAddedToThread -> стрим
    await core_consumer.run_once()  # MessageAddedToThread -> OutboundMessageRequested
    await outbound_consumer.run_once()  # Requested -> send -> Sent
    await core_consumer.run_once()  # Sent -> apply

    assert len(sender.sent) == 1
    assert sender.sent[0]["subject"].startswith("[TC-0001]")
    assert not sender.sent[0]["subject"].startswith("Re:")  # welcome — без Re:
    assert sender.sent[0]["in_reply_to"] is None
    assert sender.sent[0]["gmail_thread_id"] is None  # новая цепочка
    assert "1200" not in sender.sent[0]["body"]  # цены нет

    async with session_scope(sf) as session:
        reloaded = await SqlAlchemyThreadRepository(session).get(thread.id)
    assert reloaded is not None
    assert reloaded.external_thread_id == "gmail-T"
    outbound_msgs = [m for m in reloaded.messages if m.direction == MessageDirection.OUTBOUND]
    assert len(outbound_msgs) == 1
    assert outbound_msgs[0].external_ref == ExternalMessageRef(MessageSource.EMAIL, "gmail-M")
    # Текст в треде гарантированно равен отправленному (рендер один).
    assert outbound_msgs[0].text == sender.sent[0]["body"]
