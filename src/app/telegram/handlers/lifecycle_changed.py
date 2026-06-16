"""Handler `OfferLifecycleChanged` — заголовок топика + System-лог + снятие ✅/❌.

Бот `system`. Смена lifecycle всегда manager-relevant (переговоры завершены
вердиктом LLM/менеджера либо менеджер переиграл вердикт): (1) строка
«статус: old → new» в System-топик; (2) на терминальном lifecycle — снятие
✅/❌ с карточки (защита от стейл-флипа); (3) самоисцеление заголовка
(`title_sync`). Лог и снятие кнопок выполняются НЕЗАВИСИМО от правки
заголовка. ADR-0014/0018.
"""

from __future__ import annotations

import html

import structlog
from aiogram.exceptions import TelegramBadRequest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.platform.db.engine import session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.telegram.handlers.title_sync import sync_topic_title
from app.telegram.links import TelegramLink, TelegramLinkRepository
from app.telegram.protocols import BotClient
from app.telegram.render import build_offer_controls_markup, build_topic_title, lifecycle_label
from domain.aggregates import OfferContext
from domain.events import DomainEvent, OfferLifecycleChanged


class OfferLifecycleChangedHandler:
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
        if not isinstance(event, OfferLifecycleChanged):
            return

        # --- Шаг 0: чтение оффера + текущей связи (короткий scope) ---
        async with session_scope(self._session_factory) as session:
            offer = await OfferContextRepository(session).get_by_id(event.offer_id)
            if offer is None:
                self._log.info("lifecycle_changed.offer_missing", offer_id=str(event.offer_id))
                return
            thread_id = offer.thread_id
            if thread_id is None:
                # Топик ещё не создан — title подтянется при создании.
                self._log.info("lifecycle_changed.no_thread", offer_id=str(event.offer_id))
                return
            link = await TelegramLinkRepository(session).get_by_thread_id(thread_id)

        if link is None or link.message_thread_id is None:
            self._log.info("lifecycle_changed.topic_not_ready", offer_id=str(event.offer_id))
            return

        # System-лог и снятие ✅/❌ — НЕЗАВИСИМО от идемпотентности заголовка ниже.
        await self._post_lifecycle_log(event, offer, link)
        await self._cleanup_verdict_buttons(offer, link)

        await sync_topic_title(
            self._bot,
            self._session_factory,
            thread_id=thread_id,
            message_thread_id=link.message_thread_id,
            new_title=build_topic_title(offer),
        )

    async def _post_lifecycle_log(
        self,
        event: OfferLifecycleChanged,
        offer: OfferContext,
        link: TelegramLink,
    ) -> None:
        """Строка «статус: old → new» в System-топик."""
        if self._topic_id == 0:
            self._log.warning("lifecycle.system.topic_not_configured")
            return
        internal = str(self._chat_id).removeprefix("-100")
        href = f"https://t.me/c/{internal}/{link.message_thread_id}"
        timocom = html.escape(offer.timocom_id.value)
        old_lbl = lifecycle_label(event.old_lifecycle)
        new_lbl = lifecycle_label(event.new_lifecycle)
        await self._bot.send_message(
            self._topic_id,
            f'Оффер <a href="{href}">{timocom}</a> · статус: {old_lbl} → {new_lbl}',
        )

    async def _cleanup_verdict_buttons(
        self,
        offer: OfferContext,
        link: TelegramLink,
    ) -> None:
        """Снять ✅/❌ с карточки после завершения переговоров (ADR-0014)."""
        if not offer.lifecycle.is_terminal or link.card_message_id is None:
            return
        try:
            await self._bot.edit_message_reply_markup(
                link.card_message_id, build_offer_controls_markup(offer)
            )
        except TelegramBadRequest as exc:
            # Та же разметка → «message is not modified» проглатываем; иначе наверх.
            if "not modified" not in str(exc).lower():
                raise
