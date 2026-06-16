"""Handler `OfferLastVerdictChanged` — заголовок топика + System-лог «нужен менеджер».

Бот `system`. По смене вердикта: (1) строка «вердикт: old → new» в System-топик
только для вердиктов из `HOLD_TRIGGER` (они же ставят авто-Hold — менеджеру надо
смотреть); рабочие `price_negotiation`/`still_available` молчат — видны в
заголовке; терминальные `accepted`/`declined` логируются handler'ом lifecycle
(ADR-0018); (2) самоисцеление заголовка (`title_sync`) — на завершённом оффере
правка заголовок не меняет: терминальный lifecycle перекрывает вердикт в
`display_status`.
"""

from __future__ import annotations

import html

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

# Логируем ровно те вердикты, что ставят авто-Hold: «о чём бот замолчал —
# о том и пишет менеджеру». Единый источник набора — send-policy (ADR-0014/0018).
from app.negotiation.policy import HOLD_TRIGGER
from app.platform.db.engine import session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.telegram.handlers.title_sync import sync_topic_title
from app.telegram.links import TelegramLink, TelegramLinkRepository
from app.telegram.protocols import BotClient
from app.telegram.render import build_topic_title, verdict_label
from domain.aggregates import OfferContext
from domain.events import DomainEvent, OfferLastVerdictChanged


class OfferLastVerdictChangedHandler:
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
        if not isinstance(event, OfferLastVerdictChanged):
            return

        # --- Шаг 0: чтение оффера + текущей связи (короткий scope) ---
        async with session_scope(self._session_factory) as session:
            offer = await OfferContextRepository(session).get_by_id(event.offer_id)
            if offer is None:
                self._log.info("verdict_changed.offer_missing", offer_id=str(event.offer_id))
                return
            thread_id = offer.thread_id
            if thread_id is None:
                # Топик ещё не создан — title подтянется при создании.
                self._log.info("verdict_changed.no_thread", offer_id=str(event.offer_id))
                return
            link = await TelegramLinkRepository(session).get_by_thread_id(thread_id)

        if link is None or link.message_thread_id is None:
            self._log.info("verdict_changed.topic_not_ready", offer_id=str(event.offer_id))
            return

        # System-лог — НЕЗАВИСИМО от идемпотентности заголовка ниже.
        await self._post_verdict_log(event, offer, link)

        await sync_topic_title(
            self._bot,
            self._session_factory,
            thread_id=thread_id,
            message_thread_id=link.message_thread_id,
            new_title=build_topic_title(offer),
        )

    async def _post_verdict_log(
        self,
        event: OfferLastVerdictChanged,
        offer: OfferContext,
        link: TelegramLink,
    ) -> None:
        """Строка «вердикт: old → new» в System-топик для hold-trigger вердиктов."""
        if event.new_verdict not in HOLD_TRIGGER:
            return
        if self._topic_id == 0:
            self._log.warning("verdict.system.topic_not_configured")
            return
        internal = str(self._chat_id).removeprefix("-100")
        href = f"https://t.me/c/{internal}/{link.message_thread_id}"
        timocom = html.escape(offer.timocom_id.value)
        old_lbl = verdict_label(event.old_verdict)
        new_lbl = verdict_label(event.new_verdict)
        await self._bot.send_message(
            self._topic_id,
            f'Оффер <a href="{href}">{timocom}</a> · вердикт: {old_lbl} → {new_lbl}',
        )
