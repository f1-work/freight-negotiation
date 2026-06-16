"""Идемпотентность конвейера исходящих на передоставках.

Welcome — первое OUTBOUND-сообщение треда; гарды по уровням:
  - передоставка `ThreadCreated` → второй OUTBOUND не заводится;
  - передоставка `MessageAddedToThread` → durable-гард по `external_ref`
    (плюс Redis SETNX-резерв в `email_outbound`);
  - передоставка `OutboundMessageSent` → `has_external_message`-no-op.
"""

from __future__ import annotations

from datetime import UTC, datetime

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.email.core import EmailCoreHandlers
from app.email.events import OutboundMessageRequested, OutboundMessageSent
from app.email.outbound import OutboundHandler
from app.platform.config import Settings
from app.platform.db.engine import create_session_factory, session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from domain.entities import Message
from domain.services import create_offer
from domain.value_objects import (
    ExternalMessageRef,
    MessageDirection,
    MessageId,
    MessageSource,
)
from tests._builders import make_offer_kwargs
from tests._fakes.gmail import FakeGmailSender


async def test_thread_created_redelivery_keeps_single_outbound(
    db_engine: AsyncEngine, db_session: AsyncSession, redis_client: Redis, settings: Settings
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)

    core = EmailCoreHandlers(sf, redis_client, settings)
    payload = {"thread_id": str(thread.id), "offer_id": str(offer.id)}
    await core.on_thread_created(payload)
    await core.on_thread_created(payload)  # передоставка ThreadCreated

    async with session_scope(sf) as session:
        reloaded = await SqlAlchemyThreadRepository(session).get(thread.id)
    assert reloaded is not None
    outbound = [m for m in reloaded.messages if m.direction == MessageDirection.OUTBOUND]
    assert len(outbound) == 1  # welcome заведён ровно один раз


async def test_setnx_guards_resend_on_redelivery(
    db_engine: AsyncEngine, db_session: AsyncSession, redis_client: Redis, settings: Settings
) -> None:
    sender = FakeGmailSender()
    outbound = OutboundHandler(redis_client, sender, settings, base_backoff=0)
    payload = OutboundMessageRequested(
        thread_id="11111111-1111-1111-1111-111111111111",
        message_id="22222222-2222-2222-2222-222222222222",
        to_email="hans@example.com",
        subject="[TC-1] Привет",
        body="Здравствуйте!",
    ).to_payload()

    await outbound.on_requested(payload)
    await outbound.on_requested(payload)  # передоставка того же запроса

    assert sender.attempts == 1  # второй раз письмо НЕ ушло


async def test_message_added_redelivery_durable_guard(
    db_engine: AsyncEngine, db_session: AsyncSession, redis_client: Redis, settings: Settings
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    message_id = MessageId.generate()
    thread.add_message(
        Message.create_outbound(
            message_id=message_id,
            text="Здравствуйте!",
            created_at=datetime.now(tz=UTC),
            external_ref=ExternalMessageRef(MessageSource.EMAIL, "gmail-M"),  # уже отправлено
        )
    )
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)

    core = EmailCoreHandlers(sf, redis_client, settings)
    await core.on_message_added({"thread_id": str(thread.id), "message_id": str(message_id)})

    # durable-гард по external_ref → запрос НЕ опубликован.
    entries = await redis_client.xrange(settings.event_stream)
    assert all(fields.get("event_type") != "OutboundMessageRequested" for _id, fields in entries)


async def test_sent_redelivery_is_noop(
    db_engine: AsyncEngine, db_session: AsyncSession, redis_client: Redis, settings: Settings
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    message_id = MessageId.generate()
    thread.add_message(
        Message.create_outbound(
            message_id=message_id,
            text="Здравствуйте!",
            created_at=datetime.now(tz=UTC),
        )
    )
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)

    core = EmailCoreHandlers(sf, redis_client, settings)
    payload = OutboundMessageSent(
        thread_id=str(thread.id),
        message_id=str(message_id),
        external_thread_id="gmail-T",
        external_message_id="gmail-M",
        sent_at=datetime.now(tz=UTC).isoformat(),
    ).to_payload()
    await core.on_outbound_sent(payload)
    await core.on_outbound_sent(payload)  # передоставка Sent → has_external_message-no-op

    async with session_scope(sf) as session:
        reloaded = await SqlAlchemyThreadRepository(session).get(thread.id)
    assert reloaded is not None
    assert reloaded.external_thread_id == "gmail-T"
    outbound = [m for m in reloaded.messages if m.direction == MessageDirection.OUTBOUND]
    assert len(outbound) == 1
    assert outbound[0].external_ref == ExternalMessageRef(MessageSource.EMAIL, "gmail-M")
