"""Handler `OfferOurPriceChanged`: карточка + лог в System-топик.

Реальный PostgreSQL (ADR-0009) + fake-бот.
"""

from __future__ import annotations

from decimal import Decimal

from aiogram.exceptions import TelegramBadRequest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.platform.db.engine import create_session_factory, session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from app.telegram.handlers.our_price_changed import OurPriceChangedHandler
from app.telegram.links import TelegramLinkRepository
from domain.aggregates import OfferContext, Thread
from domain.events import OfferOurPriceChanged
from domain.services import create_offer
from domain.value_objects import Currency, OfferContextPrice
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


def _event(offer: OfferContext) -> OfferOurPriceChanged:
    return OfferOurPriceChanged(
        offer_id=offer.id,
        old_price=OfferContextPrice(amount=Decimal("900"), currency=Currency.EUR),
        new_price=OfferContextPrice(amount=Decimal("1000"), currency=Currency.EUR),
    )


def _handler(
    sf: async_sessionmaker[AsyncSession], bot: FakeBot, *, topic_id: int
) -> OurPriceChangedHandler:
    return OurPriceChangedHandler(sf, bot, chat_id=CHAT_ID, topic_id=topic_id)


async def test_edits_card_and_posts_clickable_log(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    offer, _thread = await _seed(sf, card_message_id=CARD_MSG)
    bot = FakeBot("system")

    await _handler(sf, bot, topic_id=SYSTEM_TOPIC)(_event(offer))

    assert len(bot.edited_messages) == 1
    assert bot.edited_messages[0][0] == CARD_MSG
    # Регрессия: правка текста карточки СОХРАНЯЕТ кнопки (editMessageText без
    # reply_markup стёр бы их). Передан непустой ряд управления.
    msg_id, markup = bot.edited_message_markups[0]
    assert msg_id == CARD_MSG
    assert markup is not None and len(markup.inline_keyboard[0]) >= 1
    assert len(bot.sent) == 1
    log = bot.sent[0]
    assert log.message_thread_id == SYSTEM_TOPIC
    assert "TC-0001" in log.text
    assert "900 EUR" in log.text
    assert "1000 EUR" in log.text
    assert f"t.me/c/1234567890/{OFFER_TOPIC}" in log.text


async def test_no_card_skips_edit_but_logs(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    offer, _thread = await _seed(sf, card_message_id=None)
    bot = FakeBot("system")

    await _handler(sf, bot, topic_id=SYSTEM_TOPIC)(_event(offer))

    assert bot.edited_messages == []
    assert len(bot.sent) == 1


async def test_unconfigured_system_topic_skips_log_but_edits_card(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    offer, _thread = await _seed(sf, card_message_id=CARD_MSG)
    bot = FakeBot("system")

    await _handler(sf, bot, topic_id=0)(_event(offer))

    assert len(bot.edited_messages) == 1
    assert bot.sent == []


async def test_message_not_modified_is_swallowed(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    offer, _thread = await _seed(sf, card_message_id=CARD_MSG)
    bot = FakeBot("system")
    bot.edit_message_raises = TelegramBadRequest(
        method=None,  # type: ignore[arg-type]
        message="Bad Request: message is not modified",
    )

    # Не должно пробросить исключение; лог в System-топик всё равно идёт.
    await _handler(sf, bot, topic_id=SYSTEM_TOPIC)(_event(offer))

    assert bot.edited_messages == []  # правка упала на not-modified (проглочена)
    assert len(bot.sent) == 1
