"""Handler `OfferContextHoldChanged`: кнопки карточки + лог в System-топик.

Реальный PostgreSQL (ADR-0009) + fake-бот. Образец — `test_our_price_changed_handler`.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.platform.db.engine import create_session_factory, session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from app.telegram.handlers.hold_changed import HoldChangedHandler
from app.telegram.links import TelegramLinkRepository
from domain.aggregates import OfferContext, Thread
from domain.events import OfferContextHoldChanged
from domain.services import create_offer
from tests._builders import make_offer_kwargs
from tests._fakes.telegram import FakeBot

CHAT_ID = -1001234567890
SYSTEM_TOPIC = 555
OFFER_TOPIC = 777
CARD_MSG = 42


async def _seed(
    sf: async_sessionmaker[AsyncSession],
    *,
    card_message_id: int | None,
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
            message_thread_id=OFFER_TOPIC,
            card_message_id=None,
        )
        if card_message_id is not None:
            await TelegramLinkRepository(session).set_card_message_id(thread.id, card_message_id)
    return offer, thread


def _event(offer: OfferContext, *, new_hold: bool) -> OfferContextHoldChanged:
    return OfferContextHoldChanged(
        offer_id=offer.id,
        old_hold=not new_hold,
        new_hold=new_hold,
    )


def _handler(
    sf: async_sessionmaker[AsyncSession], bot: FakeBot, *, topic_id: int
) -> HoldChangedHandler:
    return HoldChangedHandler(sf, bot, chat_id=CHAT_ID, topic_id=topic_id)


async def test_edits_buttons_and_posts_pause_log(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    offer, _thread = await _seed(sf, card_message_id=CARD_MSG)
    bot = FakeBot("system")

    await _handler(sf, bot, topic_id=SYSTEM_TOPIC)(_event(offer, new_hold=True))

    assert len(bot.edited_markups) == 1
    assert bot.edited_markups[0][0] == CARD_MSG
    assert len(bot.sent) == 1
    log = bot.sent[0]
    assert log.message_thread_id == SYSTEM_TOPIC
    assert "TC-0001" in log.text
    assert "на паузу" in log.text
    assert f"t.me/c/1234567890/{OFFER_TOPIC}" in log.text


async def test_release_log_wording(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    offer, _thread = await _seed(sf, card_message_id=CARD_MSG)
    bot = FakeBot("system")

    await _handler(sf, bot, topic_id=SYSTEM_TOPIC)(_event(offer, new_hold=False))

    assert "снят с паузы" in bot.sent[0].text


async def test_no_card_skips_edit_but_logs(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    offer, _thread = await _seed(sf, card_message_id=None)
    bot = FakeBot("system")

    await _handler(sf, bot, topic_id=SYSTEM_TOPIC)(_event(offer, new_hold=True))

    assert bot.edited_markups == []
    assert len(bot.sent) == 1


async def test_unconfigured_system_topic_skips_log_but_edits_buttons(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    offer, _thread = await _seed(sf, card_message_id=CARD_MSG)
    bot = FakeBot("system")

    await _handler(sf, bot, topic_id=0)(_event(offer, new_hold=True))

    assert len(bot.edited_markups) == 1
    assert bot.sent == []
