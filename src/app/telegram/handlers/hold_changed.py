"""Handler `OfferContextHoldChanged` — правка кнопок карточки + запись в System-топик.

Бот `system` (HTML). По смене Hold: (1) перерисовывает ряд кнопок карточки (иконка
⏸↔▶ по актуальному `on_hold`); (2) шлёт в System-топик кликабельную запись `timocom_id`
«поставлен на паузу» / «снят с паузы». Полный аналог `OurPriceChangedHandler` (ADR-0013),
отличие — правка `reply_markup` вместо текста. Карточка не опубликована
(`card_message_id` None) → правку skip, лог идёт. System-топик не настроен (=0) → лог skip
с warning, кнопки правятся.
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
from app.telegram.render import build_offer_controls_markup
from domain.aggregates import OfferContext
from domain.events import DomainEvent, OfferContextHoldChanged


class HoldChangedHandler:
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
        if not isinstance(event, OfferContextHoldChanged):
            return

        async with session_scope(self._session_factory) as session:
            offer = await OfferContextRepository(session).get_by_id(event.offer_id)
            if offer is None:
                self._log.info("hold.offer_missing", offer_id=str(event.offer_id))
                return
            link: TelegramLink | None = None
            if offer.thread_id is not None:
                link = await TelegramLinkRepository(session).get_by_thread_id(offer.thread_id)

        await self._edit_buttons(offer, link)
        await self._post_system_log(event, offer, link)

    async def _edit_buttons(self, offer: OfferContext, link: TelegramLink | None) -> None:
        if link is None or link.card_message_id is None:
            return  # карточка ещё не опубликована — мягкий skip
        try:
            await self._bot.edit_message_reply_markup(
                link.card_message_id, build_offer_controls_markup(offer)
            )
        except TelegramBadRequest as exc:
            # Та же разметка → «message is not modified» проглатываем; иначе наверх.
            if "not modified" not in str(exc).lower():
                raise

    async def _post_system_log(
        self,
        event: OfferContextHoldChanged,
        offer: OfferContext,
        link: TelegramLink | None,
    ) -> None:
        if self._topic_id == 0:
            self._log.warning("hold.system.topic_not_configured")
            return
        if link is None or link.message_thread_id is None:
            self._log.info("hold.no_topic_for_log", offer_id=str(event.offer_id))
            return
        internal = str(self._chat_id).removeprefix("-100")
        href = f"https://t.me/c/{internal}/{link.message_thread_id}"
        timocom = html.escape(offer.timocom_id.value)
        verb = "поставлен на паузу ⏸" if event.new_hold else "снят с паузы ▶️"
        await self._bot.send_message(
            self._topic_id,
            f'Оффер <a href="{href}">{timocom}</a> {verb}',
        )
