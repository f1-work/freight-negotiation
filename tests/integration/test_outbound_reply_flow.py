"""Отправка ответа в существующей email-цепочке.

Засев OUTBOUND-сообщения в тред с привязанной цепочкой → письмо уходит в той же
цепочке (gmail_thread_id + In-Reply-To на последнее входящее) → external_ref
привязан к этому сообщению. Покрывает также: INBOUND-письма не инициируют отправку
и отсутствие контакта — no-op без падения.
"""

from __future__ import annotations

from datetime import UTC, datetime

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.email.core import EmailCoreHandlers
from app.email.outbound import OutboundHandler
from app.email.raw_store import GmailRawStore
from app.platform.config import Settings
from app.platform.db.engine import create_session_factory, session_scope
from app.platform.events.consumer import StreamConsumer
from app.platform.events.envelope import EventStreamPublisher
from app.platform.events.relay import OutboxRelay
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from domain.entities import Message
from domain.services import create_offer
from domain.value_objects import (
    ExternalMessageRef,
    MessageDirection,
    MessageId,
    MessageSource,
    OfferContact,
)
from tests._builders import make_offer_kwargs
from tests._fakes.gmail import FakeGmailSender

STREAM = "domain_events"


def _inbound(text: str, ext_id: str, at: datetime) -> Message:
    return Message(
        id=MessageId.generate(),
        text=text,
        created_at=at,
        direction=MessageDirection.INBOUND,
        external_ref=ExternalMessageRef(MessageSource.EMAIL, ext_id),
    )


async def _drive(
    sf: async_sessionmaker[AsyncSession],
    redis: Redis,
    settings: Settings,
    sender: FakeGmailSender,
) -> None:
    core = EmailCoreHandlers(sf, redis, settings)
    outbound = OutboundHandler(redis, sender, settings, base_backoff=0)
    core_c = StreamConsumer(
        redis, stream=STREAM, group="email_core", consumer_name="t", handlers=core.registry()
    )
    out_c = StreamConsumer(
        redis,
        stream=STREAM,
        group="email_outbound",
        consumer_name="t",
        handlers=outbound.registry(),
    )
    await core_c.ensure_group()
    await out_c.ensure_group()
    relay = OutboxRelay(sf, EventStreamPublisher(redis, STREAM), batch_size=50)
    await relay.run_once()
    await core_c.run_once()  # ThreadCreated (guarded) + MessageAddedToThread → Requested
    await out_c.run_once()  # Requested → send → Sent(message_id)
    await core_c.run_once()  # Sent → attach_external_ref


async def test_reply_sent_in_same_thread(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    redis_client: Redis,
    settings: Settings,
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    thread.set_external_thread_id("gmail-T")  # цепочка уже привязана (welcome не сработает)
    thread.add_message(
        _inbound("Сколько за рейс?", "gmail-in-1", datetime(2026, 6, 4, 10, tzinfo=UTC))
    )
    reply = Message.create_outbound(
        message_id=MessageId.generate(),
        text="Предлагаем 1100 EUR",
        created_at=datetime(2026, 6, 4, 11, tzinfo=UTC),
    )
    thread.add_message(reply)
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)
        # Gateway-строка входящего с RFC Message-ID (как после реального приёма).
        await GmailRawStore(session).save(
            external_message_id="gmail-in-1",
            gmail_thread_id="gmail-T",
            raw_payload={},
            cleaned_text="Сколько за рейс?",
            message_id_header="<cust-1@yandex.ru>",
        )

    sender = FakeGmailSender(gmail_thread_id="gmail-T", gmail_message_id="gmail-M")
    await _drive(sf, redis_client, settings, sender)

    assert len(sender.sent) == 1
    sent = sender.sent[0]
    assert sent["subject"].startswith("Re: [TC-0001]")
    assert sent["gmail_thread_id"] == "gmail-T"
    # Тредим по RFC Message-ID кастомера, а не по gmail API id (фикс Яндекс-кейса).
    assert sent["in_reply_to"] == "<cust-1@yandex.ru>"
    assert sent["references"] == "<cust-1@yandex.ru>"
    assert sent["in_reply_to"] != "gmail-in-1"
    assert sent["body"] == "Предлагаем 1100 EUR"

    async with session_scope(sf) as session:
        reloaded = await SqlAlchemyThreadRepository(session).get(thread.id)
    assert reloaded is not None
    saved_reply = reloaded.get_message_by_id(reply.id)
    assert saved_reply is not None
    assert saved_reply.external_ref == ExternalMessageRef(MessageSource.EMAIL, "gmail-M")


async def test_inbound_message_does_not_send(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    redis_client: Redis,
    settings: Settings,
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    thread.set_external_thread_id("gmail-T2")
    thread.add_message(_inbound("Входящее", "gmail-in-2", datetime(2026, 6, 4, 9, tzinfo=UTC)))
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)

    sender = FakeGmailSender(gmail_thread_id="gmail-T2", gmail_message_id="gmail-M2")
    await _drive(sf, redis_client, settings, sender)

    assert sender.sent == []  # входящее письмо не инициирует отправку


async def test_reply_without_contact_email_is_noop(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    redis_client: Redis,
    settings: Settings,
) -> None:
    sf = create_session_factory(db_engine)
    kwargs = make_offer_kwargs(contact=OfferContact(first_name="Hans", last_name="M", email=None))
    offer, thread = create_offer(**kwargs)  # type: ignore[arg-type]
    thread.set_external_thread_id("gmail-T3")
    reply = Message.create_outbound(
        message_id=MessageId.generate(),
        text="Ответ без адресата",
        created_at=datetime(2026, 6, 4, 12, tzinfo=UTC),
    )
    thread.add_message(reply)
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)

    sender = FakeGmailSender(gmail_thread_id="gmail-T3", gmail_message_id="gmail-M3")
    await _drive(sf, redis_client, settings, sender)

    assert sender.sent == []  # нет контакта → письма нет, без падения
    async with session_scope(sf) as session:
        reloaded = await SqlAlchemyThreadRepository(session).get(thread.id)
    assert reloaded is not None
    assert reloaded.get_message_by_id(reply.id).external_ref is None  # type: ignore[union-attr]
