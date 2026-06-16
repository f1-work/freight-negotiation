"""Очистка входящего end-to-end (PG): только строка клиента, raw неизменяем.

На зафиксированном кейсе остаётся только строка клиента; `raw_payload`
байт-в-байт сохраняется. Дополнительно — Stage-2 вычитание плоской (без `>`)
копии известного прошлого треда.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.email.gmail.mapper import GmailMapper
from app.email.inbound import InboundProcessor
from app.email.raw_store import GmailInboundRawModel
from app.platform.db.engine import create_session_factory, session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from domain.entities import Message
from domain.services import create_offer
from domain.value_objects import MessageDirection, MessageId, ProcessingResult
from tests._builders import make_offer_kwargs
from tests._fakes.email_fixtures import load_email_fixture
from tests._fakes.gmail import FakeGmailReader, make_gmail_payload

GMAIL_THREAD = "gmail-thread-cleaning"
OUR_EMAIL = "ops@timocom.com"
WELCOME = (
    "Здравствуйте, Hans Müller! Готовы предложить вам груз по маршруту. "
    "С уважением, команда TimoCom"
)
CLIENT_LINE = "Hello, no equipment exchange give me full info about cargo"


async def _seed_thread_with_welcome(sf):
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    thread.set_external_thread_id(GMAIL_THREAD)
    thread.add_message(Message.create_outbound(MessageId.generate(), WELCOME, datetime.now(tz=UTC)))
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)
    return thread


async def test_cleaning_keeps_only_client_line_and_raw_unchanged(
    db_engine: AsyncEngine, db_session: AsyncSession
) -> None:
    sf = create_session_factory(db_engine)
    thread = await _seed_thread_with_welcome(sf)

    fixture = load_email_fixture("client_quote_signature_ru")
    payload = make_gmail_payload(
        message_id="clean-1",
        thread_id=GMAIL_THREAD,
        body=fixture["raw_body"],
        from_email=fixture["from_email"],
    )
    reader = FakeGmailReader({"clean-1": payload})
    processor = InboundProcessor(sf, reader, GmailMapper(), our_email=OUR_EMAIL)

    assert await processor.process("clean-1") == ProcessingResult.ADDED

    async with session_scope(sf) as session:
        reloaded = await SqlAlchemyThreadRepository(session).get(thread.id)
        raw_row = await session.scalar(
            select(GmailInboundRawModel).where(
                GmailInboundRawModel.external_message_id == "clean-1"
            )
        )
    assert reloaded is not None
    inbound = [m for m in reloaded.messages if m.direction == MessageDirection.INBOUND]
    assert len(inbound) == 1
    assert inbound[0].text == CLIENT_LINE
    assert raw_row is not None
    assert raw_row.raw_payload == payload  # raw неизменяем
    assert raw_row.cleaned_text == CLIENT_LINE  # cleaned = финальный (Stage-2) текст


async def test_stage2_subtracts_plain_quoted_prior_block(
    db_engine: AsyncEngine, db_session: AsyncSession
) -> None:
    sf = create_session_factory(db_engine)
    thread = await _seed_thread_with_welcome(sf)

    # Входящее: новая строка клиента + ПЛОСКАЯ (без `>`) копия welcome — убирает Stage 2.
    body = f"Беру груз, согласен.\n\n{WELCOME}"
    payload = make_gmail_payload(
        message_id="clean-2", thread_id=GMAIL_THREAD, body=body, from_email="hans@example.com"
    )
    reader = FakeGmailReader({"clean-2": payload})
    processor = InboundProcessor(sf, reader, GmailMapper(), our_email=OUR_EMAIL)

    assert await processor.process("clean-2") == ProcessingResult.ADDED

    async with session_scope(sf) as session:
        reloaded = await SqlAlchemyThreadRepository(session).get(thread.id)
    assert reloaded is not None
    inbound = [m for m in reloaded.messages if m.direction == MessageDirection.INBOUND]
    assert len(inbound) == 1
    assert inbound[0].text == "Беру груз, согласен."
