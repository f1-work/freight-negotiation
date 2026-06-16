"""Строгая идемпотентность отправки ответа.

- передоставка запроса не шлёт второе письмо (резерв `outbound:sent:{message_id}`);
- терминальный отказ снимает резерв (можно отправить повторно);
- OUTBOUND-сообщение с уже стоящим `external_ref` письма не инициирует.
"""

from __future__ import annotations

from datetime import UTC, datetime

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.email.core import EmailCoreHandlers
from app.email.events import OutboundMessageRequested
from app.email.outbound import OutboundHandler
from app.platform.config import Settings
from app.platform.db.engine import create_session_factory, session_scope
from app.platform.events.consumer import StreamConsumer
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from domain.entities import Message
from domain.services import create_offer
from domain.value_objects import ExternalMessageRef, MessageId, MessageSource, ThreadId
from tests._builders import make_offer_kwargs
from tests._fakes.gmail import FakeGmailSender

STREAM = "domain_events"


def _reply_request(message_id: str) -> OutboundMessageRequested:
    return OutboundMessageRequested(
        thread_id=str(ThreadId.generate()),
        message_id=message_id,
        to_email="hans@spedition-mueller.de",
        subject="Re: [TC-0001] оффер",
        body="ответ",
        external_thread_id="gmail-T",
    )


async def test_reservation_blocks_duplicate_send(
    redis_client: Redis,
    settings: Settings,
) -> None:
    sender = FakeGmailSender(gmail_thread_id="gmail-T", gmail_message_id="gmail-M")
    outbound = OutboundHandler(redis_client, sender, settings, base_backoff=0)
    payload = _reply_request(str(MessageId.generate())).to_payload()

    await outbound.on_requested(payload)
    await outbound.on_requested(payload)  # передоставка того же запроса

    assert len(sender.sent) == 1


async def test_reservation_released_on_failure(
    redis_client: Redis,
    settings: Settings,
) -> None:
    sender = FakeGmailSender(fail_forever=True)
    outbound = OutboundHandler(redis_client, sender, settings, base_backoff=0)
    message_id = str(MessageId.generate())
    payload = _reply_request(message_id).to_payload()

    await outbound.on_requested(payload)

    assert sender.sent == []
    # Резерв снят → повторная отправка возможна.
    assert await redis_client.get(f"outbound:sent:{message_id}") is None


async def test_already_sent_message_not_resent(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    redis_client: Redis,
    settings: Settings,
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    thread.set_external_thread_id("gmail-T")
    already_sent = Message.create_outbound(
        message_id=MessageId.generate(),
        text="уже отправлено",
        created_at=datetime(2026, 6, 4, 13, tzinfo=UTC),
        external_ref=ExternalMessageRef(MessageSource.EMAIL, "gmail-existing"),
    )
    thread.add_message(already_sent)
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)

    sender = FakeGmailSender()
    core = EmailCoreHandlers(sf, redis_client, settings)
    outbound = OutboundHandler(redis_client, sender, settings, base_backoff=0)
    out_c = StreamConsumer(
        redis_client,
        stream=STREAM,
        group="email_outbound",
        consumer_name="t",
        handlers=outbound.registry(),
    )
    await out_c.ensure_group()

    await core.on_message_added({"thread_id": str(thread.id), "message_id": str(already_sent.id)})
    await out_c.run_once()

    assert sender.sent == []  # external_ref уже стоит → durable-гард, не шлём
