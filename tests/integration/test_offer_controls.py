"""Приём нажатий `OfferControls`: toggle Hold, ✉️ (замок + XADD + лог).

Реальный PostgreSQL (ADR-0009) + реальный Redis (замок + стрим). Бот — fake; тяжёлую
часть (LLM) тут не гоняем — её делает воркер по событию `ManualAnalysisRequested`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.negotiation.events import manual_analysis_lock_key
from app.platform.db.engine import create_session_factory, session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from app.telegram.links import TelegramLinkRepository
from app.telegram.updates import OfferControls
from domain.aggregates import OfferContext, Thread
from domain.services import create_offer
from domain.value_objects import Currency, OfferContextPrice
from tests._builders import make_offer_kwargs
from tests._fakes.telegram import FakeBot

CHAT_ID = -1001234567890
SYSTEM_TOPIC = 555
OFFER_TOPIC = 777
STREAM = "test_manual_events"


@dataclass
class FakeQuery:
    """Минимальный двойник aiogram `CallbackQuery` (без сети)."""

    data: str | None
    message: object | None = None
    answers: list[str | None] = field(default_factory=list)

    async def answer(self, text: str | None = None, show_alert: bool = False) -> None:
        self.answers.append(text)


async def _seed(sf: async_sessionmaker[AsyncSession]) -> tuple[OfferContext, Thread]:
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
    return offer, thread


def _controls(sf: async_sessionmaker[AsyncSession], bot: FakeBot, redis: Redis) -> OfferControls:
    return OfferControls(
        chat_id=CHAT_ID,
        system_topic_id=SYSTEM_TOPIC,
        session_factory=sf,
        redis=redis,
        system_bot=bot,
        event_stream=STREAM,
        lock_ttl=45,
    )


async def test_hold_release_requires_our_price_then_toggles(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    redis_client: Redis,
) -> None:
    """Оффер рождён на паузе (ADR-0016): тап без цены — тост, с ценой — снятие/постановка."""
    sf = create_session_factory(db_engine)
    offer, _thread = await _seed(sf)
    controls = _controls(sf, FakeBot("system"), redis_client)

    # Рождён на паузе; цены нет → снятие запрещено, тост.
    query = FakeQuery(data=f"hold:{offer.id.value}")
    await controls.on_callback(query)
    assert query.answers == ["сначала укажите нашу цену"]
    async with session_scope(sf) as session:
        o1 = await OfferContextRepository(session).get_by_id(offer.id)
    assert o1 is not None and o1.on_hold is True

    # Менеджер задал цену → снятие проходит.
    async with session_scope(sf) as session:
        repo = OfferContextRepository(session)
        loaded = await repo.get_by_id(offer.id)
        assert loaded is not None
        loaded.update_our_price(OfferContextPrice(amount=Decimal("1000"), currency=Currency.EUR))
        await repo.save(loaded)
    await controls.on_callback(FakeQuery(data=f"hold:{offer.id.value}"))
    async with session_scope(sf) as session:
        o2 = await OfferContextRepository(session).get_by_id(offer.id)
    assert o2 is not None and o2.on_hold is False

    # Обратный тап ставит на паузу.
    await controls.on_callback(FakeQuery(data=f"hold:{offer.id.value}"))
    async with session_scope(sf) as session:
        o3 = await OfferContextRepository(session).get_by_id(offer.id)
    assert o3 is not None and o3.on_hold is True


async def test_manual_free_locks_publishes_and_logs(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    redis_client: Redis,
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread = await _seed(sf)
    bot = FakeBot("system")
    controls = _controls(sf, bot, redis_client)

    await controls.on_callback(FakeQuery(data=f"manual:{offer.id.value}"))

    lock = manual_analysis_lock_key(thread.id)
    assert await redis_client.exists(lock) == 1
    assert await redis_client.ttl(lock) > 0  # барьер самоосвободится по TTL
    assert await redis_client.xlen(STREAM) == 1  # XADD ManualAnalysisRequested
    assert len(bot.sent) == 1  # строка «вручную» в System-топик
    log = bot.sent[0]
    assert log.message_thread_id == SYSTEM_TOPIC
    assert "TC-0001" in log.text
    assert "✉️" in log.text
    assert f"t.me/c/1234567890/{OFFER_TOPIC}" in log.text


async def test_manual_when_locked_no_second_publish(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    redis_client: Redis,
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread = await _seed(sf)
    bot = FakeBot("system")
    controls = _controls(sf, bot, redis_client)
    # Замок уже занят (запуск «в полёте»).
    await redis_client.set(manual_analysis_lock_key(thread.id), "1")

    query = FakeQuery(data=f"manual:{offer.id.value}")
    await controls.on_callback(query)

    assert query.answers == ["уже выполняется"]
    assert await redis_client.xlen(STREAM) == 0  # второго XADD нет → ≤1 письмо
    assert bot.sent == []
