"""Handler `OfferOurPriceChanged` — правка карточки + запись в System-топик.

Бот `system` (HTML). По событию смены «нашей цены»: (1) перерисовывает
закреплённую карточку оффера новой `our_price`; (2) шлёт в System-топик
(`telegram_system_topic_id`) кликабельную запись `timocom_id` со старой → новой
ценой. Карточка не опубликована (`card_message_id` None) → правку skip, лог идёт.
System-топик не настроен (=0) → лог skip с warning, карточка правится.
"""

from __future__ import annotations

import html

import structlog
from aiogram.exceptions import TelegramBadRequest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.platform.db.engine import session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.telegram.links import TelegramLink, TelegramLinkRepository
from app.telegram.protocols import BotClient
from app.telegram.render import _fmt_price, build_offer_controls_markup, render_offer_card
from domain.aggregates import OfferContext
from domain.events import DomainEvent, OfferOurPriceChanged


class OurPriceChangedHandler:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        bot: BotClient,
        *,
        chat_id: int,
        topic_id: int,
    ) -> None:
        self._session_factory = session_factory
        self._bot = bot
        self._chat_id = chat_id
        self._topic_id = topic_id
        self._log = structlog.get_logger(__name__)

    async def __call__(self, event: DomainEvent) -> None:
        if not isinstance(event, OfferOurPriceChanged):
            return

        async with session_scope(self._session_factory) as session:
            offer = await OfferContextRepository(session).get_by_id(event.offer_id)
            if offer is None:
                self._log.info("our_price.offer_missing", offer_id=str(event.offer_id))
                return
            link: TelegramLink | None = None
            if offer.thread_id is not None:
                link = await TelegramLinkRepository(session).get_by_thread_id(offer.thread_id)

        await self._edit_card(offer, link)
        await self._post_system_log(event, offer, link)

    async def _edit_card(self, offer: OfferContext, link: TelegramLink | None) -> None:
        if link is None or link.card_message_id is None:
            return  # карточка ещё не опубликована — мягкий skip
        try:
            # reply_markup ОБЯЗАТЕЛЕН: editMessageText без него стёр бы кнопки карточки.
            await self._bot.edit_message_text(
                link.card_message_id,
                render_offer_card(offer),
                build_offer_controls_markup(offer),
            )
        except TelegramBadRequest as exc:
            # Тем же текстом → «message is not modified» проглатываем; иначе наверх.
            if "not modified" not in str(exc).lower():
                raise

    async def _post_system_log(
        self,
        event: OfferOurPriceChanged,
        offer: OfferContext,
        link: TelegramLink | None,
    ) -> None:
        if self._topic_id == 0:
            self._log.warning("our_price.system.topic_not_configured")
            return
        if link is None or link.message_thread_id is None:
            self._log.info("our_price.no_topic_for_log", offer_id=str(event.offer_id))
            return
        text = self._format(event, offer, link.message_thread_id)
        await self._bot.send_message(self._topic_id, text)

    def _format(
        self,
        event: OfferOurPriceChanged,
        offer: OfferContext,
        message_thread_id: int,
    ) -> str:
        internal = str(self._chat_id).removeprefix("-100")
        href = f"https://t.me/c/{internal}/{message_thread_id}"
        timocom = html.escape(offer.timocom_id.value)
        old = _fmt_price(event.old_price)  # уже HTML-escaped (см. render._fmt_price)
        new = _fmt_price(event.new_price)
        return f'В оффере <a href="{href}">{timocom}</a> сменилась наша цена: {old} → {new}'
