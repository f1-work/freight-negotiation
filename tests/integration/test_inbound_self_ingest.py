"""Гард self-ingest (PG): наша почта не идёт в raw/домен.

Письмо с `from == наш ящик` отсекается до очистки/raw/домена; чужой `from` —
обычный путь.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.email.gmail.mapper import GmailMapper
from app.email.inbound import InboundProcessor
from app.email.raw_store import GmailInboundRawModel
from app.platform.db.engine import create_session_factory, session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from domain.services import create_offer
from domain.value_objects import MessageDirection, ProcessingResult
from tests._builders import make_offer_kwargs
from tests._fakes.gmail import FakeGmailReader, make_gmail_payload

GMAIL_THREAD = "gmail-thread-self"
OUR_EMAIL = "ops@timocom.com"


async def _seed_linked_thread(sf):
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    thread.set_external_thread_id(GMAIL_THREAD)
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)
    return thread


async def test_self_mail_skipped_no_raw_no_domain(
    db_engine: AsyncEngine, db_session: AsyncSession
) -> None:
    sf = create_session_factory(db_engine)
    thread = await _seed_linked_thread(sf)

    # `From` == наш ящик (даже в другом регистре) → отсекаем.
    payload = make_gmail_payload(
        message_id="self-1",
        thread_id=GMAIL_THREAD,
        body="наш исходящий текст",
        from_email="OPS@Timocom.com",
    )
    reader = FakeGmailReader({"self-1": payload})
    processor = InboundProcessor(sf, reader, GmailMapper(), our_email=OUR_EMAIL)

    assert await processor.process("self-1") == ProcessingResult.SKIPPED_SELF

    async with session_scope(sf) as session:
        raw_count = await session.scalar(select(func.count()).select_from(GmailInboundRawModel))
        reloaded = await SqlAlchemyThreadRepository(session).get(thread.id)
    assert raw_count == 0  # raw не записан
    assert reloaded is not None
    assert [m for m in reloaded.messages if m.direction == MessageDirection.INBOUND] == []


async def test_foreign_mail_takes_normal_path(
    db_engine: AsyncEngine, db_session: AsyncSession
) -> None:
    sf = create_session_factory(db_engine)
    await _seed_linked_thread(sf)

    payload = make_gmail_payload(
        message_id="foreign-1",
        thread_id=GMAIL_THREAD,
        body="Беру груз.",
        from_email="hans@example.com",
    )
    reader = FakeGmailReader({"foreign-1": payload})
    processor = InboundProcessor(sf, reader, GmailMapper(), our_email=OUR_EMAIL)

    assert await processor.process("foreign-1") == ProcessingResult.ADDED
