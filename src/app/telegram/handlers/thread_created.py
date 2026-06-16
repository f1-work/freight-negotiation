"""Handler `ThreadCreated` — топик + закреплённая карточка (бот `system`).

Идемпотентный stepwise-handler. Владеет НЕСКОЛЬКИМИ ПОСЛЕДОВАТЕЛЬНЫМИ
`session_scope` (по чекпоинту на шаг; ADR-0002 дополнение): внешний вызов
Telegram — ВНЕ scope, запись чекпоинта — в коротком scope сразу после.
Дедуп по `thread_id`.

Дополнительно объявляет новый оффер в System-топике (он рождается на паузе,
ADR-0016 — менеджеру нужно задать цену и снять паузу, иначе переговоры не
начнутся). Объявление — в ветке первого создания топика: передоставка
события его не дублирует.
"""

from __future__ import annotations

import html

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.platform.db.engine import session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.telegram.links import TelegramLinkRepository
from app.telegram.protocols import BotClient
from app.telegram.render import build_offer_controls_markup, build_topic_title, render_offer_card
from domain.aggregates import OfferContext
from domain.events import DomainEvent, ThreadCreated


class ThreadCreatedHandler:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        bot: BotClient,
        chat_id: int,
        *,
        system_topic_id: int = 0,
    ) -> None:
        self._session_factory = session_factory
        self._bot = bot
        self._chat_id = chat_id
        self._system_topic_id = system_topic_id
        self._log = structlog.get_logger(__name__)

    async def __call__(self, event: DomainEvent) -> None:
        if not isinstance(event, ThreadCreated):
            return

        # --- Шаг 0: чтение оффера + текущей связи (короткий scope) ---
        async with session_scope(self._session_factory) as session:
            offer = await OfferContextRepository(session).get_by_id(event.offer_id)
            link = await TelegramLinkRepository(session).get_by_thread_id(event.thread_id)

        if offer is None:
            # Событие опередило запись агрегата / оффер удалён → no-op.
            self._log.info("thread_created.offer_missing", thread_id=str(event.thread_id))
            return

        title = build_topic_title(offer)
        card = render_offer_card(offer)

        message_thread_id = link.message_thread_id if link else None
        card_message_id = link.card_message_id if link else None

        # --- Шаг 1: создать топик (если ещё нет) ---
        if message_thread_id is None:
            message_thread_id = await self._bot.create_forum_topic(title)
            async with session_scope(self._session_factory) as session:
                await TelegramLinkRepository(session).upsert(
                    thread_id=event.thread_id,
                    offer_id=offer.id,
                    chat_id=self._chat_id,
                    title=title,
                    message_thread_id=message_thread_id,
                    card_message_id=None,
                )
            await self._announce_new_offer(offer, message_thread_id)

        # --- Шаг 2: опубликовать карточку (если ещё нет) ---
        if card_message_id is None:
            card_message_id = await self._bot.send_message(
                message_thread_id, card, build_offer_controls_markup(offer)
            )
            async with session_scope(self._session_factory) as session:
                await TelegramLinkRepository(session).set_card_message_id(
                    event.thread_id, card_message_id
                )

        # --- Шаг 3: закрепить (идемпотентно, без чекпоинта) ---
        await self._bot.pin_chat_message(message_thread_id, card_message_id)

    async def _announce_new_offer(self, offer: OfferContext, message_thread_id: int) -> None:
        """Объявление в System-топик: оффер родился на паузе — нужны цена и ▶️.

        Вызывается только из ветки первого создания топика, поэтому
        передоставка события объявление не дублирует. Падение между
        созданием топика и объявлением теряет одну запись — приемлемо,
        System-топик не источник истины. `system_topic_id == 0` —
        задокументированное отключение (см. Settings), молчаливый skip.
        """
        if self._system_topic_id == 0:
            return
        internal = str(self._chat_id).removeprefix("-100")
        href = f"https://t.me/c/{internal}/{message_thread_id}"
        timocom = html.escape(offer.timocom_id.value)
        await self._bot.send_message(
            self._system_topic_id,
            f'Новый оффер <a href="{href}">{timocom}</a>: создан на паузе — '
            "задайте цену и снимите паузу (▶️ на карточке), чтобы запустить переговоры.",
        )
