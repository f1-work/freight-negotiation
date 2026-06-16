"""Приём Telegram-апдейтов: гигиена форумных топиков + «число → наша цена» (ADR-0015).

Третья задача бот-процесса (помимо relay-loop и StreamConsumer): aiogram
`Dispatcher.start_polling` на `system` — он админ и при выключенном privacy mode
видит все сообщения группы.

Политика на каждое сообщение в наших форумных топиках:
1. **Перехват «число»:** если ВСЁ сообщение — число, обновляем
   `OfferContext.our_price` (доменный мутатор → событие `OfferOurPriceChanged` →
   карточка/лог приедут отдельным fan-out handler'ом), затем удаляем сообщение.
2. **Гигиена:** иначе любое сообщение НЕ от наших ботов удаляется — сервисные
   форума всегда, обычные если отправитель не из наших трёх ботов.

Гигиена «вдогонку», не превентив; нет права удалять → warning, процесс жив.
"""

from __future__ import annotations

import contextlib
import html
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

import structlog
from aiogram import Dispatcher, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, Message
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.negotiation.events import (
    ManualAnalysisRequested,
    manual_analysis_lock_key,
    publish_manual_analysis,
)
from app.platform.db.engine import session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.telegram.links import TelegramLink, TelegramLinkRepository
from app.telegram.protocols import BotClient
from app.telegram.render import (
    ACCEPT_ACTION,
    DECLINE_ACTION,
    HOLD_ACTION,
    MANUAL_ACTION,
    build_offer_controls_markup,
)
from domain.aggregates import OfferContext
from domain.exceptions import OurPriceRequiredError
from domain.value_objects import Currency, OfferContextPrice, OfferId

# Поля `Message`, маркирующие сервисное сообщение форума (Telegram-«шум»).
_FORUM_SERVICE_FIELDS = (
    "forum_topic_created",
    "forum_topic_edited",
    "forum_topic_closed",
    "forum_topic_reopened",
    "general_forum_topic_hidden",
    "general_forum_topic_unhidden",
    "pinned_message",
)

# Числовая часть: цифры + опц. одиночный десятичный разделитель (1–2 знака).
# Разделитель тысяч — пробел (склеиваем токены); `1.000,50` не поддерживаем намеренно.
_NUMBER_RE = re.compile(r"^\d+([.,]\d{1,2})?$")
_SYMBOL_CURRENCY = {"€": Currency.EUR, "$": Currency.USD, "£": Currency.GBP}


def _is_forum_service(message: Message) -> bool:
    return any(getattr(message, name, None) is not None for name in _FORUM_SERVICE_FIELDS)


@dataclass(frozen=True)
class ParsedNumber:
    amount: Decimal
    currency: Currency | None


def _as_currency(token: str) -> Currency | None:
    try:
        return Currency(token.upper())
    except ValueError:
        return None


def parse_number_message(text: str) -> ParsedNumber | None:
    """Строгий разбор «всё сообщение — число» (+ опц. валюта/разделители тысяч).

    None, если сообщение не является целиком числом (`цена 1000`, буквы, пусто).
    Валюта — символом (€/$/£) или ISO-кодом в начале/конце; иначе None.
    """
    raw = text.strip()
    if not raw:
        return None

    currency: Currency | None = None
    for symbol, cur in _SYMBOL_CURRENCY.items():
        if raw.startswith(symbol):
            currency, raw = cur, raw[len(symbol) :].strip()
            break
        if raw.endswith(symbol):
            currency, raw = cur, raw[: -len(symbol)].strip()
            break

    tokens = raw.split()
    if not tokens:
        return None
    if currency is None:
        if (head := _as_currency(tokens[0])) is not None:
            currency, tokens = head, tokens[1:]
        elif (tail := _as_currency(tokens[-1])) is not None:
            currency, tokens = tail, tokens[:-1]
    if not tokens:
        return None

    number = "".join(tokens)  # пробелы между группами цифр = разделители тысяч
    if not _NUMBER_RE.match(number):
        return None
    try:
        amount = Decimal(number.replace(",", "."))
    except InvalidOperation:
        return None
    if amount <= 0:
        return None
    return ParsedNumber(amount=amount, currency=currency)


class TopicHygiene:
    """Решение об удалении + обработчик апдейта (перехват числа → цена + гигиена)."""

    def __init__(
        self,
        chat_id: int,
        our_bot_ids: set[int],
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        self._chat_id = chat_id
        self._our_bot_ids = our_bot_ids
        self._session_factory = session_factory
        self._log = structlog.get_logger(__name__)

    def should_delete(self, message: Message) -> bool:
        if message.chat.id != self._chat_id:
            return False  # не наш чат
        if message.message_thread_id is None:
            return False  # general / не форумный топик — не наша зона
        if _is_forum_service(message):
            return True  # сервисный шум форума — всегда (даже от наших действий)
        # обычное сообщение: удаляем, если отправитель не из наших ботов
        # (зеркало manager/customer и сводки system — оставляем).
        sender = message.from_user
        return sender is None or sender.id not in self._our_bot_ids

    async def on_message(self, message: Message) -> None:
        if not self.should_delete(message):
            return
        await self._maybe_apply_price(message)  # «число» ДО общего удаления
        await self._delete(message)

    async def _maybe_apply_price(self, message: Message) -> None:
        text = message.text
        topic_id = message.message_thread_id
        if text is None or topic_id is None:
            return
        parsed = parse_number_message(text)
        if parsed is None:
            return
        async with session_scope(self._session_factory) as session:
            link = await TelegramLinkRepository(session).get_by_message_thread_id(topic_id)
            if link is None:
                return
            offer = await OfferContextRepository(session).get_by_id(link.offer_id, for_update=True)
            if offer is None:
                return
            currency = parsed.currency or offer.our_price.currency or offer.customer_price.currency
            if currency is None:
                # Валюты нет нигде — цену не меняем (сообщение всё равно удалим).
                return
            offer.update_our_price(OfferContextPrice(amount=parsed.amount, currency=currency))
            await OfferContextRepository(session).save(offer)

    async def _delete(self, message: Message) -> None:
        try:
            await message.delete()
        except Exception as exc:  # нет прав / уже удалено — гигиена не валит процесс
            self._log.warning(
                "hygiene.delete_forbidden",
                message_thread_id=message.message_thread_id,
                error=str(exc),
            )


def parse_callback_data(data: str | None) -> tuple[str, str] | None:
    """Строгий разбор `"<action>:<offer_id>"`; None при мусоре/чужом формате."""
    if not data or ":" not in data:
        return None
    action, _, offer_id = data.partition(":")
    if action not in (HOLD_ACTION, MANUAL_ACTION, ACCEPT_ACTION, DECLINE_ACTION) or not offer_id:
        return None
    return action, offer_id


class OfferControls:
    """Приём нажатий ряда карточки: ✅/❌ — вердикт, ⏸/▶ — Hold, ✉️ — ручной запуск.

    Лёгкий callback-хендлер: тяжёлое (LLM + отправка) делает negotiation-воркер по
    событию `ManualAnalysisRequested` — иначе не уложиться в окно ответа Telegram и
    блокируется bot-loop (ADR-0013). Резолв оффера — по `offer_id` в `callback_data`.
    """

    def __init__(
        self,
        *,
        chat_id: int,
        system_topic_id: int,
        session_factory: async_sessionmaker[AsyncSession],
        redis: Redis,
        system_bot: BotClient,
        event_stream: str,
        lock_ttl: int,
    ) -> None:
        self._chat_id = chat_id
        self._system_topic_id = system_topic_id
        self._session_factory = session_factory
        self._redis = redis
        self._system_bot = system_bot
        self._event_stream = event_stream
        self._lock_ttl = lock_ttl
        self._log = structlog.get_logger(__name__)

    async def on_callback(self, query: CallbackQuery) -> None:
        parsed = parse_callback_data(query.data)
        if parsed is None:
            await query.answer()
            return
        action, offer_id_str = parsed
        try:
            offer_id = OfferId.from_string(offer_id_str)
        except (ValueError, TypeError):
            await query.answer()
            return
        if action == HOLD_ACTION:
            await self._toggle_hold(query, offer_id)
        elif action == ACCEPT_ACTION:
            await self._accept(query, offer_id)
        elif action == DECLINE_ACTION:
            await self._decline(query, offer_id)
        elif action == MANUAL_ACTION:
            await self._manual(query, offer_id)
        else:  # распарсено, но не разведено — безопасный no-op
            await query.answer()

    async def _toggle_hold(self, query: CallbackQuery, offer_id: OfferId) -> None:
        async with session_scope(self._session_factory) as session:
            repo = OfferContextRepository(session)
            offer = await repo.get_by_id(offer_id, for_update=True)
            if offer is None:
                await query.answer("оффер не найден")
                return
            if offer.on_hold:
                try:
                    offer.release_hold()
                except OurPriceRequiredError:
                    # Домен запрещает снимать паузу без our_price (ADR-0016).
                    await query.answer("сначала укажите нашу цену")
                    return
            else:
                offer.place_on_hold()
            await repo.save(offer)
        # Иконку карточки и строку в System-топик правит fan-out HoldChangedHandler
        # (единый путь и для тапа, и при иных сменах Hold) — разметку здесь не трогаем.
        await query.answer()

    async def _accept(self, query: CallbackQuery, offer_id: OfferId) -> None:
        """Ручной вердикт «принято» (ADR-0014/0018): lifecycle ACCEPTED + Hold в одном UoW.

        Заголовок, кнопка ⏸↔▶, строка статуса и снятие ✅/❌ — fan-out handler'ы
        (`OfferLifecycleChangedHandler` + `HoldChangedHandler`); разметку здесь
        не трогаем (паттерн `_toggle_hold`). Дабл-тап безопасен: домен no-op на
        равенстве. Команда менеджера переигрывает и завершённые переговоры
        (исправление ошибочного ❌).
        """
        async with session_scope(self._session_factory) as session:
            repo = OfferContextRepository(session)
            offer = await repo.get_by_id(offer_id, for_update=True)
            if offer is None:
                await query.answer("оффер не найден")
                return
            offer.accept()
            offer.place_on_hold()
            await repo.save(offer)
        await query.answer()

    async def _decline(self, query: CallbackQuery, offer_id: OfferId) -> None:
        """Ручной вердикт «отказ» (ADR-0014/0018): DECLINED + Hold + закрытие топика.

        Закрытие форумного топика — app-действие НА КНОПКЕ ❌ (не на событии DECLINED):
        обратимо, зеркало переписки цело; LLM-выставленный DECLINED топик не трогает.
        """
        async with session_scope(self._session_factory) as session:
            repo = OfferContextRepository(session)
            offer = await repo.get_by_id(offer_id, for_update=True)
            if offer is None:
                await query.answer("оффер не найден")
                return
            link: TelegramLink | None = None
            if offer.thread_id is not None:
                link = await TelegramLinkRepository(session).get_by_thread_id(offer.thread_id)
            offer.decline()
            offer.place_on_hold()
            await repo.save(offer)
        await self._close_topic(link)
        await query.answer()

    async def _close_topic(self, link: TelegramLink | None) -> None:
        """Закрыть (не удалить) форумный топик; повтор/нет прав — мягкий warning."""
        if link is None or link.message_thread_id is None:
            return
        try:
            await self._system_bot.close_forum_topic(link.message_thread_id)
        except Exception as exc:  # уже закрыт / нет прав — гигиена не валит callback
            self._log.warning(
                "decline.close_topic_failed",
                message_thread_id=link.message_thread_id,
                error=str(exc),
            )

    async def _manual(self, query: CallbackQuery, offer_id: OfferId) -> None:
        async with session_scope(self._session_factory) as session:
            offer = await OfferContextRepository(session).get_by_id(offer_id)
            if offer is None:
                await query.answer("оффер не найден")
                return
            link: TelegramLink | None = None
            if offer.thread_id is not None:
                link = await TelegramLinkRepository(session).get_by_thread_id(offer.thread_id)

        if offer.thread_id is None:
            await query.answer("нет треда")
            return
        thread_id = offer.thread_id

        # Замок «в полёте» ДО XADD: занято → no-op + тост. Снимет воркер по
        # завершении пайплайна или по TTL (ADR-0013).
        locked = await self._redis.set(
            manual_analysis_lock_key(thread_id), "1", nx=True, ex=self._lock_ttl
        )
        if not locked:
            await query.answer("уже выполняется")
            return

        await self._mark_pending(query, offer)  # ✉️→⏳ (UX, не гарантия)
        await query.answer()
        await publish_manual_analysis(
            self._redis,
            self._event_stream,
            ManualAnalysisRequested(thread_id=str(thread_id.value)),
        )
        await self._post_manual_log(offer, link)

    async def _mark_pending(self, query: CallbackQuery, offer: OfferContext) -> None:
        if not isinstance(query.message, Message):
            return
        # Гонка тап↔правка разметки — допустимо (гарантия — на замке).
        with contextlib.suppress(TelegramBadRequest):
            await query.message.edit_reply_markup(
                reply_markup=build_offer_controls_markup(offer, manual_pending=True)
            )

    async def _post_manual_log(self, offer: OfferContext, link: TelegramLink | None) -> None:
        """Строка в System-топик с пометкой «вручную», отличимая от авто-ответа;
        клик на `timocom_id` ведёт в топик (как в `OurPriceChangedHandler`)."""
        if self._system_topic_id == 0:
            self._log.warning("manual.system.topic_not_configured")
            return
        if link is None or link.message_thread_id is None:
            self._log.info("manual.no_topic_for_log", offer_id=str(offer.id))
            return
        internal = str(self._chat_id).removeprefix("-100")
        href = f"https://t.me/c/{internal}/{link.message_thread_id}"
        timocom = html.escape(offer.timocom_id.value)
        text = f'В оффере <a href="{href}">{timocom}</a> запущен анализ вручную ✉️'
        await self._system_bot.send_message(self._system_topic_id, text)


def build_hygiene_dispatcher(
    chat_id: int,
    our_bot_ids: set[int],
    session_factory: async_sessionmaker[AsyncSession],
) -> Dispatcher:
    """Собирает Dispatcher с роутером гигиены для polling'а `system`-ботом."""
    hygiene = TopicHygiene(chat_id, our_bot_ids, session_factory)
    router = Router(name="topic-hygiene")
    router.message.register(hygiene.on_message)
    dispatcher = Dispatcher()
    dispatcher.include_router(router)
    return dispatcher
