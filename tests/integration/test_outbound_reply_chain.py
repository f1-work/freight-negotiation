"""Многошаговая переписка в одной цепочке.

Два последовательных исходящих (со входящим между) → оба письма в той же
цепочке, второе тредится от последнего входящего, тема всегда один `Re:`.
"""

from __future__ import annotations

from datetime import UTC, datetime

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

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
    ThreadId,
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


async def test_two_replies_stay_in_one_chain(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    redis_client: Redis,
    settings: Settings,
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    thread_id: ThreadId = thread.id
    thread.set_external_thread_id("gmail-T")
    thread.add_message(
        _inbound("Первый вопрос", "gmail-in-1", datetime(2026, 6, 4, 10, tzinfo=UTC))
    )
    reply1 = Message.create_outbound(
        message_id=MessageId.generate(),
        text="Ответ 1",
        created_at=datetime(2026, 6, 4, 11, tzinfo=UTC),
    )
    thread.add_message(reply1)
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)
        await GmailRawStore(session).save(
            external_message_id="gmail-in-1",
            gmail_thread_id="gmail-T",
            raw_payload={},
            cleaned_text="Первый вопрос",
            message_id_header="<cust-1@yandex.ru>",
        )

    sender = FakeGmailSender(gmail_thread_id="gmail-T", message_ids=["gmail-M1", "gmail-M2"])
    core = EmailCoreHandlers(sf, redis_client, settings)
    outbound = OutboundHandler(redis_client, sender, settings, base_backoff=0)
    core_c = StreamConsumer(
        redis_client, stream=STREAM, group="email_core", consumer_name="t", handlers=core.registry()
    )
    out_c = StreamConsumer(
        redis_client,
        stream=STREAM,
        group="email_outbound",
        consumer_name="t",
        handlers=outbound.registry(),
    )
    await core_c.ensure_group()
    await out_c.ensure_group()
    relay = OutboxRelay(sf, EventStreamPublisher(redis_client, STREAM), batch_size=50)

    async def pump() -> None:
        await relay.run_once()
        await core_c.run_once()
        await out_c.run_once()
        await core_c.run_once()

    await pump()  # первый ответ

    # Второй раунд: пришло новое входящее, добавляем второй исходящий.
    async with session_scope(sf) as session:
        repo = SqlAlchemyThreadRepository(session)
        loaded = await repo.get(thread_id)
        assert loaded is not None
        loaded.add_message(
            _inbound("Второй вопрос", "gmail-in-2", datetime(2026, 6, 4, 12, tzinfo=UTC))
        )
        reply2 = Message.create_outbound(
            message_id=MessageId.generate(),
            text="Ответ 2",
            created_at=datetime(2026, 6, 4, 13, tzinfo=UTC),
        )
        loaded.add_message(reply2)
        await repo.save(loaded)
        await GmailRawStore(session).save(
            external_message_id="gmail-in-2",
            gmail_thread_id="gmail-T",
            raw_payload={},
            cleaned_text="Второй вопрос",
            message_id_header="<cust-2@yandex.ru>",
        )

    await pump()  # второй ответ

    assert len(sender.sent) == 2
    assert all(s["gmail_thread_id"] == "gmail-T" for s in sender.sent)
    for s in sender.sent:
        assert s["subject"].startswith("Re: [TC-0001]")
        assert not s["subject"].startswith("Re: Re:")  # хвост Re: не растёт
    # Второй ответ тредится по RFC Message-ID последнего входящего (не gmail API id).
    assert sender.sent[1]["in_reply_to"] == "<cust-2@yandex.ru>"

    async with session_scope(sf) as session:
        reloaded = await SqlAlchemyThreadRepository(session).get(thread_id)
    assert reloaded is not None
    refs = {
        m.external_ref.external_message_id
        for m in reloaded.messages
        if m.direction == MessageDirection.OUTBOUND and m.external_ref is not None
    }
    assert refs == {"gmail-M1", "gmail-M2"}
