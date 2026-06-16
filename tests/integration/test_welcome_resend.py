"""✉️ переотправляет welcome, если тот не ушёл (PG + Redis).

Без отправленного welcome у треда нет `external_thread_id` — входящие физически
не могут заматчиться, переписка мертва. `email_core` слушает `ManualAnalysisRequested`:
первый OUTBOUND без `external_ref` при отсутствии INBOUND переотправляется ТЕМ ЖЕ
`message_id` — идемпотентность конвейера исходящих сохраняется (ADR-0011).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.email.core import EmailCoreHandlers
from app.platform.config import Settings
from app.platform.db.engine import create_session_factory, session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from domain.aggregates import OfferContext, Thread
from domain.entities import Message
from domain.services import create_offer
from domain.value_objects import (
    ExternalMessageRef,
    MessageDirection,
    MessageId,
    MessageSource,
)
from tests._builders import make_offer_kwargs

STREAM = "domain_events"


async def _seed(
    sf: async_sessionmaker[AsyncSession],
) -> tuple[OfferContext, Thread]:
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)
    return offer, thread


async def _requested_events(redis_client: Redis) -> list[dict]:
    entries = await redis_client.xrange(STREAM)
    return [
        json.loads(fields["payload"])
        for _, fields in entries
        if fields.get("event_type") == "OutboundMessageRequested"
    ]


async def test_manual_request_resends_unsent_welcome(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    redis_client: Redis,
    settings: Settings,
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread = await _seed(sf)
    handlers = EmailCoreHandlers(sf, redis_client, settings)

    # Welcome заведён (первый OUTBOUND), но отправка не подтверждена.
    await handlers.on_thread_created({"thread_id": str(thread.id), "offer_id": str(offer.id)})

    await handlers.on_manual_requested({"thread_id": str(thread.id)})

    requested = await _requested_events(redis_client)
    assert len(requested) == 1
    async with session_scope(sf) as session:
        saved = await SqlAlchemyThreadRepository(session).get(thread.id)
    assert saved is not None
    welcome = saved.messages[0]
    # Тот же message_id — конвейер исходящих остаётся идемпотентным.
    assert requested[0]["message_id"] == str(welcome.id.value)
    assert requested[0]["to_email"] == offer.contact.email
    assert requested[0]["subject"].startswith(f"[{offer.timocom_id.value}]")


async def test_manual_request_noop_when_welcome_sent(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    redis_client: Redis,
    settings: Settings,
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread = await _seed(sf)
    handlers = EmailCoreHandlers(sf, redis_client, settings)
    await handlers.on_thread_created({"thread_id": str(thread.id), "offer_id": str(offer.id)})

    # Подтверждаем отправку welcome (как сделал бы OutboundMessageSent).
    async with session_scope(sf) as session:
        repo = SqlAlchemyThreadRepository(session)
        saved = await repo.get(thread.id)
        assert saved is not None
        saved.set_external_thread_id("gmail-thread-1")
        saved.attach_external_ref(
            saved.messages[0].id,
            ExternalMessageRef(source=MessageSource.EMAIL, external_message_id="ext-1"),
        )
        await repo.save(saved)

    await handlers.on_manual_requested({"thread_id": str(thread.id)})

    assert await _requested_events(redis_client) == []


async def test_manual_request_noop_when_inbound_exists(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    redis_client: Redis,
    settings: Settings,
) -> None:
    """Есть INBOUND → переписка живёт; ✉️ — зона анализа (negotiation), не email."""
    sf = create_session_factory(db_engine)
    offer, thread = await _seed(sf)
    handlers = EmailCoreHandlers(sf, redis_client, settings)
    await handlers.on_thread_created({"thread_id": str(thread.id), "offer_id": str(offer.id)})

    async with session_scope(sf) as session:
        repo = SqlAlchemyThreadRepository(session)
        saved = await repo.get(thread.id)
        assert saved is not None
        saved.set_external_thread_id("gmail-thread-1")
        saved.attach_external_ref(
            saved.messages[0].id,
            ExternalMessageRef(source=MessageSource.EMAIL, external_message_id="ext-1"),
        )
        saved.add_message(
            Message(
                id=MessageId.generate(),
                text="Здравствуйте, цена интересует",
                created_at=datetime.now(tz=UTC),
                direction=MessageDirection.INBOUND,
                external_ref=ExternalMessageRef(
                    source=MessageSource.EMAIL, external_message_id="ext-2"
                ),
            )
        )
        await repo.save(saved)

    await handlers.on_manual_requested({"thread_id": str(thread.id)})

    assert await _requested_events(redis_client) == []
