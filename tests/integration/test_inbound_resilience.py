"""Устойчивость входа: watermark-продолжение и full-resync (PG + Redis)."""

from __future__ import annotations

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.email.gmail.mapper import GmailMapper
from app.email.inbound import InboundProcessor
from app.email.worker import HISTORY_WATERMARK_KEY, inbound_tick
from app.platform.config import Settings
from app.platform.db.engine import create_session_factory, session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from domain.services import create_offer
from domain.value_objects import MessageDirection
from tests._builders import make_offer_kwargs
from tests._fakes.gmail import FakeGmailReader, make_gmail_payload

GMAIL_THREAD = "gmail-thread-resilience"


async def _seed_linked_thread(sf):
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    thread.set_external_thread_id(GMAIL_THREAD)
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)
    return thread


async def test_first_tick_sets_watermark_only(
    db_engine: AsyncEngine, db_session: AsyncSession, redis_client: Redis, settings: Settings
) -> None:
    sf = create_session_factory(db_engine)
    reader = FakeGmailReader({}, history_id="100")
    inbound = InboundProcessor(sf, reader, GmailMapper())

    await inbound_tick(inbound, reader, redis_client, settings)

    assert await redis_client.get(HISTORY_WATERMARK_KEY) == "100"


async def test_tick_processes_added_and_advances_watermark(
    db_engine: AsyncEngine, db_session: AsyncSession, redis_client: Redis, settings: Settings
) -> None:
    sf = create_session_factory(db_engine)
    thread = await _seed_linked_thread(sf)
    await redis_client.set(HISTORY_WATERMARK_KEY, "100")  # как после перезапуска

    payload = make_gmail_payload(message_id="r-1", thread_id=GMAIL_THREAD, body="Ответ клиента.")
    reader = FakeGmailReader({"r-1": payload}, history_id="200", added_ids=["r-1"])
    inbound = InboundProcessor(sf, reader, GmailMapper())

    await inbound_tick(inbound, reader, redis_client, settings)

    assert await redis_client.get(HISTORY_WATERMARK_KEY) == "200"
    async with session_scope(sf) as session:
        reloaded = await SqlAlchemyThreadRepository(session).get(thread.id)
    inbound_msgs = [m for m in reloaded.messages if m.direction == MessageDirection.INBOUND]
    assert len(inbound_msgs) == 1


async def test_stale_history_triggers_full_resync(
    db_engine: AsyncEngine, db_session: AsyncSession, redis_client: Redis, settings: Settings
) -> None:
    sf = create_session_factory(db_engine)
    thread = await _seed_linked_thread(sf)
    await redis_client.set(HISTORY_WATERMARK_KEY, "999")  # протухший historyId

    payload = make_gmail_payload(message_id="r-2", thread_id=GMAIL_THREAD, body="Ещё ответ.")
    reader = FakeGmailReader({"r-2": payload}, history_id="300", stale=True)
    inbound = InboundProcessor(sf, reader, GmailMapper())

    await inbound_tick(inbound, reader, redis_client, settings)

    assert await redis_client.get(HISTORY_WATERMARK_KEY) == "300"
    async with session_scope(sf) as session:
        reloaded = await SqlAlchemyThreadRepository(session).get(thread.id)
    inbound_msgs = [m for m in reloaded.messages if m.direction == MessageDirection.INBOUND]
    assert len(inbound_msgs) == 1
