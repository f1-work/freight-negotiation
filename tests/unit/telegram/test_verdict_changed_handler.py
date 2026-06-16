"""Handler `OfferLastVerdictChanged`: title-самоисцеление + System-лог hold-trigger вердиктов.

Реальный PostgreSQL (ADR-0009) + fake-бот. Покрывает: правку title + чекпоинт,
самоисцеление (edit зовётся всегда; TOPIC_NOT_MODIFIED глотается; невалидный топик
не синхронизирует БД-копию), молчание рабочих вердиктов и строку «вердикт: old → new»
для hold-trigger вердиктов; кнопки карточки handler вердиктов НЕ трогает (ADR-0018).
"""

from __future__ import annotations

from aiogram.exceptions import TelegramBadRequest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.platform.db.engine import create_session_factory, session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from app.telegram.handlers.verdict_changed import OfferLastVerdictChangedHandler
from app.telegram.links import TelegramLinkRepository
from app.telegram.render import build_topic_title
from domain.aggregates import OfferContext, Thread
from domain.events import OfferLastVerdictChanged
from domain.services import create_offer
from domain.value_objects import AnalysisVerdict, OfferId
from tests._builders import make_offer_kwargs
from tests._fakes.telegram import FakeBot

CHAT_ID = -1001234567890
TOPIC_ID = 777
SYSTEM_TOPIC = 555
CARD_ID = 9001


def _handler(sf: async_sessionmaker[AsyncSession], bot: FakeBot) -> OfferLastVerdictChangedHandler:
    return OfferLastVerdictChangedHandler(sf, bot, chat_id=CHAT_ID, topic_id=SYSTEM_TOPIC)


async def _seed(
    sf: async_sessionmaker[AsyncSession],
    *,
    verdict: AnalysisVerdict,
    link_title: str | None,
    card_message_id: int | None = None,
) -> tuple[OfferContext, Thread]:
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    offer.apply_verdict(verdict)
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


def _event(offer: OfferContext, old: AnalysisVerdict | None = None) -> OfferLastVerdictChanged:
    assert offer.last_verdict is not None
    return OfferLastVerdictChanged(
        offer_id=offer.id, old_verdict=old, new_verdict=offer.last_verdict
    )


async def test_working_verdict_edits_title_and_checkpoints_silently(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    old_title = "🆕 (новый) что-то старое · #0000"
    offer, thread = await _seed(sf, verdict=AnalysisVerdict.PRICE_NEGOTIATION, link_title=old_title)

    bot = FakeBot("system")
    await _handler(sf, bot)(_event(offer))

    expected = build_topic_title(offer)
    assert bot.edited_topics == [(TOPIC_ID, expected)]
    assert "(торг)" in expected
    # Рабочий вердикт не шумит в System-топик и не трогает кнопки.
    assert bot.sent == []
    assert bot.edited_markups == []

    async with session_scope(sf) as session:
        link = await TelegramLinkRepository(session).get_by_thread_id(thread.id)
    assert link is not None
    assert link.title == expected


async def test_edit_called_even_when_title_matches_db_copy_self_heal(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    """Самоисцеление: даже когда БД-копия заголовка уже актуальна, edit ВСЁ РАВНО зовётся
    (БД-копия не используется как признак «нечего править» — иначе при рассинхроне
    БД↔Telegram правка залипает навсегда)."""
    sf = create_session_factory(db_engine)
    offer, _thread = await _seed(
        sf, verdict=AnalysisVerdict.PRICE_NEGOTIATION, link_title="placeholder"
    )
    current = build_topic_title(offer)
    # БД-копия заголовка уже «актуальна» — но реальный Telegram мог разойтись.
    async with session_scope(sf) as session:
        await TelegramLinkRepository(session).set_title(offer.thread_id, current)

    bot = FakeBot("system")
    await _handler(sf, bot)(_event(offer))

    assert bot.edited_topics == [(TOPIC_ID, current)]


async def test_topic_not_modified_is_swallowed_and_title_synced(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    """TOPIC_NOT_MODIFIED проглатывается, БД-копия синхронизируется."""
    sf = create_session_factory(db_engine)
    offer, thread = await _seed(
        sf, verdict=AnalysisVerdict.PRICE_NEGOTIATION, link_title="старый рассинхрон"
    )
    expected = build_topic_title(offer)
    bot = FakeBot("system")
    bot.edit_topic_raises = TelegramBadRequest(
        method=None,  # type: ignore[arg-type]
        message="Bad Request: TOPIC_NOT_MODIFIED",
    )

    # Не должно пробросить исключение.
    await _handler(sf, bot)(_event(offer))

    async with session_scope(sf) as session:
        link = await TelegramLinkRepository(session).get_by_thread_id(thread.id)
    assert link is not None and link.title == expected  # БД-копия синхронизирована


async def test_invalid_topic_is_logged_and_title_not_synced(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    """Невалидный/удалённый топик не валит обработку; БД-копия НЕ синхронизируется."""
    sf = create_session_factory(db_engine)
    old_title = "🆕 (новый) старое имя · #0000"
    offer, thread = await _seed(sf, verdict=AnalysisVerdict.PRICE_NEGOTIATION, link_title=old_title)
    bot = FakeBot("system")
    bot.edit_topic_raises = TelegramBadRequest(
        method=None,  # type: ignore[arg-type]
        message="Bad Request: TOPIC_ID_INVALID",
    )

    # Не должно пробросить исключение.
    await _handler(sf, bot)(_event(offer))

    async with session_scope(sf) as session:
        link = await TelegramLinkRepository(session).get_by_thread_id(thread.id)
    assert link is not None and link.title == old_title  # БД-копию не трогаем


async def test_hold_trigger_verdict_posts_log_but_keeps_buttons(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    """PRICE_REJECTED → строка «вердикт: …» есть, кнопки карточки не трогаются."""
    sf = create_session_factory(db_engine)
    offer, _thread = await _seed(
        sf, verdict=AnalysisVerdict.PRICE_REJECTED, link_title="старый", card_message_id=CARD_ID
    )

    bot = FakeBot("system")
    await _handler(sf, bot)(_event(offer, old=AnalysisVerdict.PRICE_NEGOTIATION))

    assert len(bot.sent) == 1
    log = bot.sent[0]
    assert log.message_thread_id == SYSTEM_TOPIC
    assert "вердикт:" in log.text and "цена отклонена" in log.text
    assert f"t.me/c/1234567890/{TOPIC_ID}" in log.text
    assert bot.edited_markups == []  # кнопки — зона handler'а lifecycle


async def test_first_verdict_logs_old_as_new_label(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    """Первый анализ (old_verdict=None) в логе показывается как «новый»."""
    sf = create_session_factory(db_engine)
    offer, _thread = await _seed(sf, verdict=AnalysisVerdict.UNCLEAR, link_title="старый")

    bot = FakeBot("system")
    await _handler(sf, bot)(_event(offer, old=None))

    assert len(bot.sent) == 1
    assert "новый → неясно" in bot.sent[0].text


async def test_topic_not_ready_is_skipped(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    offer, _thread = await _seed(sf, verdict=AnalysisVerdict.PRICE_NEGOTIATION, link_title=None)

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
    event = OfferLastVerdictChanged(
        offer_id=OfferId.generate(),
        old_verdict=None,
        new_verdict=AnalysisVerdict.PRICE_NEGOTIATION,
    )

    await _handler(sf, bot)(event)

    assert bot.edited_topics == []
    assert bot.sent == []
