"""Handler `OfferLifecycleChanged`: title + System-лог + снятие ✅/❌ (ADR-0014/0018).

Реальный PostgreSQL (ADR-0009) + fake-бот. Покрывает: строку «статус: old → new»
в System-топик, снятие ✅/❌ на терминальном lifecycle, независимость лога от правки
заголовка, закрытие топика — НЕ из handler'а (только кнопка ❌), отсутствие
оффера/топика — skip.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.platform.db.engine import create_session_factory, session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from app.telegram.handlers.lifecycle_changed import OfferLifecycleChangedHandler
from app.telegram.links import TelegramLinkRepository
from app.telegram.render import build_topic_title
from domain.aggregates import OfferContext, Thread
from domain.events import OfferLifecycleChanged
from domain.services import create_offer
from domain.value_objects import OfferId, OfferLifecycle
from tests._builders import make_offer_kwargs
from tests._fakes.telegram import FakeBot

CHAT_ID = -1001234567890
TOPIC_ID = 777
SYSTEM_TOPIC = 555
CARD_ID = 9001


def _handler(sf: async_sessionmaker[AsyncSession], bot: FakeBot) -> OfferLifecycleChangedHandler:
    return OfferLifecycleChangedHandler(sf, bot, chat_id=CHAT_ID, topic_id=SYSTEM_TOPIC)


async def _seed(
    sf: async_sessionmaker[AsyncSession],
    *,
    finished: str | None,
    link_title: str | None,
    card_message_id: int | None = None,
) -> tuple[OfferContext, Thread]:
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    if finished == "accept":
        offer.accept()
    elif finished == "decline":
        offer.decline()
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)
        if link_title is not None:
            await TelegramLinkRepository(session).upsert(
                thread_id=thread.id,
                offer_id=offer.id,
                chat_id=CHAT_ID,
                title=link_title,
                message_thread_id=TOPIC_ID,
                card_message_id=card_message_id,
            )
    return offer, thread


def _event(offer: OfferContext) -> OfferLifecycleChanged:
    return OfferLifecycleChanged(
        offer_id=offer.id,
        old_lifecycle=OfferLifecycle.ACTIVE,
        new_lifecycle=offer.lifecycle,
    )


async def test_accepted_posts_status_log_and_removes_verdicts(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    """ACCEPTED → строка статуса в System-топик + снятие ✅/❌ с карточки + title."""
    sf = create_session_factory(db_engine)
    offer, thread = await _seed(sf, finished="accept", link_title="старый", card_message_id=CARD_ID)

    bot = FakeBot("system")
    await _handler(sf, bot)(_event(offer))

    # System-лог «статус: в работе → принято».
    assert len(bot.sent) == 1
    log = bot.sent[0]
    assert log.message_thread_id == SYSTEM_TOPIC
    assert "статус:" in log.text and "принято" in log.text
    assert f"t.me/c/1234567890/{TOPIC_ID}" in log.text
    # Снятие ✅/❌: карточка перерисована рядом без вердиктов.
    assert len(bot.edited_markups) == 1
    msg_id, markup = bot.edited_markups[0]
    assert msg_id == CARD_ID
    texts = [b.text for b in markup.inline_keyboard[0]]
    assert "✅" not in texts and "❌" not in texts
    # Заголовок самоисцеляется и чекпоинтится в БД.
    expected = build_topic_title(offer)
    assert bot.edited_topics == [(TOPIC_ID, expected)]
    async with session_scope(sf) as session:
        link = await TelegramLinkRepository(session).get_by_thread_id(thread.id)
    assert link is not None and link.title == expected


async def test_declined_logs_cleanup_but_handler_never_closes_topic(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    """DECLINED → строка + снятие ✅/❌; топик handler НЕ закрывает
    (закрытие — только кнопкой ❌; LLM-выставленный DECLINED топик не трогает)."""
    sf = create_session_factory(db_engine)
    offer, _thread = await _seed(
        sf, finished="decline", link_title="старый", card_message_id=CARD_ID
    )

    bot = FakeBot("system")
    await _handler(sf, bot)(_event(offer))

    assert len(bot.sent) == 1 and "отказ" in bot.sent[0].text
    assert len(bot.edited_markups) == 1
    texts = [b.text for b in bot.edited_markups[0][1].inline_keyboard[0]]
    assert "✅" not in texts and "❌" not in texts
    # Ключевое: handler lifecycle топик НЕ закрывает (это делает только callback ❌).
    assert bot.closed_topics == []


async def test_topic_not_ready_is_skipped(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    # Оффер и тред есть, но связи (топика) ещё нет.
    offer, _thread = await _seed(sf, finished="accept", link_title=None)

    bot = FakeBot("system")
    await _handler(sf, bot)(_event(offer))

    assert bot.edited_topics == []
    assert bot.sent == []


async def test_missing_offer_is_skipped(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    bot = FakeBot("system")
    event = OfferLifecycleChanged(
        offer_id=OfferId.generate(),
        old_lifecycle=OfferLifecycle.ACTIVE,
        new_lifecycle=OfferLifecycle.ACCEPTED,
    )

    await _handler(sf, bot)(event)

    assert bot.edited_topics == []
    assert bot.sent == []
