"""Перехват «число» в приёме апдейтов (реальный PG + fake message).

Проверяет: число → `our_price` обновлён + сообщение удалено; фраза → удалено без
смены цены; топик без оффера → удалено; валюты нет нигде → цену не меняем.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.platform.db.engine import create_session_factory, session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from app.telegram.links import TelegramLinkRepository
from app.telegram.updates import TopicHygiene
from domain.aggregates import OfferContext, Thread
from domain.services import create_offer
from domain.value_objects import Currency, OfferContextPrice, OfferId
from tests._builders import make_offer_kwargs

CHAT_ID = -1001234567890
OFFER_TOPIC = 777
OUR_BOT_IDS = {100, 200, 300}


@dataclass
class FakeChat:
    id: int


@dataclass
class FakeUser:
    id: int


@dataclass
class FakeMessage:
    chat: FakeChat
    message_thread_id: int | None
    from_user: FakeUser | None
    text: str | None
    deleted: bool = False

    async def delete(self) -> None:
        self.deleted = True


def _msg(text: str, *, topic: int = OFFER_TOPIC) -> FakeMessage:
    return FakeMessage(FakeChat(CHAT_ID), topic, FakeUser(999), text)


async def _seed(
    sf: async_sessionmaker[AsyncSession],
    **offer_overrides: object,
) -> tuple[OfferContext, Thread]:
    offer, thread = create_offer(**make_offer_kwargs(**offer_overrides))  # type: ignore[arg-type]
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
    return offer, thread


async def _our_price(sf: async_sessionmaker[AsyncSession], offer_id: OfferId) -> OfferContextPrice:
    async with session_scope(sf) as session:
        offer = await OfferContextRepository(session).get_by_id(offer_id)
    assert offer is not None
    return offer.our_price


async def test_number_updates_our_price_and_deletes(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    offer, _thread = await _seed(sf)  # customer_price = 1200 EUR
    hygiene = TopicHygiene(CHAT_ID, OUR_BOT_IDS, sf)
    msg = _msg("1000")

    await hygiene.on_message(msg)  # type: ignore[arg-type]

    assert msg.deleted is True
    price = await _our_price(sf, offer.id)
    assert price.amount == Decimal("1000")
    assert price.currency == Currency.EUR  # унаследована из customer_price


async def test_phrase_is_not_price_just_deletes(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    offer, _thread = await _seed(sf)
    hygiene = TopicHygiene(CHAT_ID, OUR_BOT_IDS, sf)
    msg = _msg("цена 1000")

    await hygiene.on_message(msg)  # type: ignore[arg-type]

    assert msg.deleted is True
    assert (await _our_price(sf, offer.id)).is_empty


async def test_unknown_topic_deletes_without_price_change(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    hygiene = TopicHygiene(CHAT_ID, OUR_BOT_IDS, sf)
    msg = _msg("1000", topic=424242)  # топик без связи с оффером

    await hygiene.on_message(msg)  # type: ignore[arg-type]

    assert msg.deleted is True  # удалено как шум, без падения


async def test_no_currency_anywhere_keeps_price(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    # ни в our_price, ни в customer_price валюты нет.
    offer, _thread = await _seed(sf, customer_price=OfferContextPrice())
    hygiene = TopicHygiene(CHAT_ID, OUR_BOT_IDS, sf)
    msg = _msg("1000")

    await hygiene.on_message(msg)  # type: ignore[arg-type]

    assert msg.deleted is True
    assert (await _our_price(sf, offer.id)).is_empty  # цена не тронута
