"""Вход → MessageProcessingService (PG, Gmail замокан).

Исходы домена: ADDED (норма), ALREADY_PROCESSED (дедуп), MANUAL_REVIEW_REQUIRED
(нет привязанного треда — Thread НЕ создаётся).
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.email.gmail.mapper import GmailMapper
from app.email.inbound import InboundProcessor
from app.email.raw_store import GmailInboundRawModel
from app.platform.db.engine import create_session_factory, session_scope
from app.platform.persistence.models import ThreadModel
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from domain.services import create_offer
from domain.value_objects import MessageDirection, ProcessingResult
from tests._builders import make_offer_kwargs
from tests._fakes.gmail import FakeGmailReader, make_gmail_payload

GMAIL_THREAD = "gmail-thread-linked"


async def _seed_linked_thread(sf):
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    thread.set_external_thread_id(GMAIL_THREAD)
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)
    return thread


async def test_inbound_added_then_dedup(db_engine: AsyncEngine, db_session: AsyncSession) -> None:
    sf = create_session_factory(db_engine)
    thread = await _seed_linked_thread(sf)

    payload = make_gmail_payload(
        message_id="m-1", thread_id=GMAIL_THREAD, body="Беру груз, подтверждаю."
    )
    reader = FakeGmailReader({"m-1": payload})
    processor = InboundProcessor(sf, reader, GmailMapper())

    assert await processor.process("m-1") == ProcessingResult.ADDED
    # Повтор того же письма — дедуп по external_ref.
    assert await processor.process("m-1") == ProcessingResult.ALREADY_PROCESSED

    async with session_scope(sf) as session:
        reloaded = await SqlAlchemyThreadRepository(session).get(thread.id)
        raw_count = await session.scalar(select(func.count()).select_from(GmailInboundRawModel))
    assert reloaded is not None
    inbound = [m for m in reloaded.messages if m.direction == MessageDirection.INBOUND]
    assert len(inbound) == 1
    assert inbound[0].text == "Беру груз, подтверждаю."
    assert raw_count == 1  # raw сохранён (raw + cleaned)


async def test_inbound_unlinked_thread_is_manual_review_no_thread_created(
    db_engine: AsyncEngine, db_session: AsyncSession
) -> None:
    sf = create_session_factory(db_engine)
    payload = make_gmail_payload(
        message_id="m-2", thread_id="gmail-thread-UNKNOWN", body="Письмо в чужой цепочке."
    )
    reader = FakeGmailReader({"m-2": payload})
    processor = InboundProcessor(sf, reader, GmailMapper())

    assert await processor.process("m-2") == ProcessingResult.MANUAL_REVIEW_REQUIRED

    async with session_scope(sf) as session:
        thread_count = await session.scalar(select(func.count()).select_from(ThreadModel))
    assert thread_count == 0  # входящее НИКОГДА не создаёт Thread
