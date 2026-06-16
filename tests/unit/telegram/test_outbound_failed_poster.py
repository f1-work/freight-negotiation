"""System-топик: отказ отправки письма виден менеджеру, а не только в structlog.

Отказ welcome/ответа (`OutboundMessageFailed`) иначе остаётся лишь в логах
контейнера — зеркало молчит, менеджер не знает. Poster кладёт запись в System-топик
с подсказкой ✉️ (переотправка через `email_core`).
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.platform.db.engine import create_session_factory, session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from app.telegram.handlers.outbound_failed import OutboundFailedPoster
from app.telegram.links import TelegramLinkRepository
from domain.aggregates import OfferContext, Thread
from domain.services import create_offer
from tests._builders import make_offer_kwargs
from tests._fakes.telegram import FakeBot

CHAT_ID = -1001234567890
SYSTEM_TOPIC_ID = 258


async def _seed_with_topic(
    sf: async_sessionmaker[AsyncSession],
) -> tuple[OfferContext, Thread]:
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)
        await TelegramLinkRepository(session).upsert(
            thread_id=thread.id,
            offer_id=offer.id,
            chat_id=CHAT_ID,
            title="t",
            message_thread_id=777,
            card_message_id=None,
        )
    return offer, thread


def _payload(thread: Thread, reason: str = "invalid_grant: Token has been expired") -> dict:
    return {
        "thread_id": str(thread.id),
        "message_id": "11111111-1111-1111-1111-111111111111",
        "reason": reason,
        "occurred_at": "",
    }


async def test_failed_outbound_posted_to_system_topic(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread = await _seed_with_topic(sf)
    bot = FakeBot("system")

    poster = OutboundFailedPoster(sf, bot, chat_id=CHAT_ID, topic_id=SYSTEM_TOPIC_ID)
    await poster(_payload(thread))

    assert len(bot.sent) == 1
    msg = bot.sent[0]
    assert msg.message_thread_id == SYSTEM_TOPIC_ID
    assert offer.timocom_id.value in msg.text
    assert "не отправлено" in msg.text
    assert "invalid_grant" in msg.text
    # Подсказка менеджеру, как переотправить.
    assert "✉️" in msg.text


async def test_topic_not_configured_is_soft_skip(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    _, thread = await _seed_with_topic(sf)
    bot = FakeBot("system")

    poster = OutboundFailedPoster(sf, bot, chat_id=CHAT_ID, topic_id=0)
    await poster(_payload(thread))

    assert bot.sent == []


async def test_thread_missing_is_noop(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    bot = FakeBot("system")

    poster = OutboundFailedPoster(sf, bot, chat_id=CHAT_ID, topic_id=SYSTEM_TOPIC_ID)
    await poster(
        {
            "thread_id": "00000000-0000-0000-0000-000000000000",
            "message_id": "m",
            "reason": "x",
            "occurred_at": "",
        }
    )

    assert bot.sent == []
