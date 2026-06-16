"""Handler `OutboundMessageFailed` — запись об отказе отправки в System-топик.

Интеграционное событие email-канала (ADR-0011): конверт самоописываемый,
поэтому handler читает payload как dict и не импортирует email-контекст
(имя события продублировано литералом в воркере сознательно).

Отказ отправки иначе виден только в structlog воркера — менеджер о нём не
узнаёт. Запись подсказывает ✉️: для треда без переписки `email_core`
переотправляет по нему неотправленный welcome.
"""

from __future__ import annotations

import html
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.platform.db.engine import session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from app.telegram.links import TelegramLinkRepository
from app.telegram.protocols import BotClient
from domain.value_objects import ThreadId

# Длинные стектрейсы Gmail в лог-топике не нужны — хватает первой строки причины.
_REASON_LIMIT = 200


class OutboundFailedPoster:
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

    async def __call__(self, payload: dict[str, Any]) -> None:
        if self._topic_id == 0:
            self._log.warning("outbound_failed.system.topic_not_configured")
            return
        thread_id = ThreadId.from_string(payload["thread_id"])

        async with session_scope(self._session_factory) as session:
            thread = await SqlAlchemyThreadRepository(session).get(thread_id)
            if thread is None:
                self._log.info("outbound_failed.thread_missing", thread_id=str(thread_id))
                return
            offer = await OfferContextRepository(session).get_by_id(thread.offer_id)
            if offer is None:
                self._log.info("outbound_failed.offer_missing", thread_id=str(thread_id))
                return
            link = await TelegramLinkRepository(session).get_by_thread_id(thread_id)

        offer_ref = html.escape(offer.timocom_id.value)
        if link is not None and link.message_thread_id is not None:
            internal = str(self._chat_id).removeprefix("-100")
            href = f"https://t.me/c/{internal}/{link.message_thread_id}"
            offer_ref = f'<a href="{href}">{offer_ref}</a>'
        reason = html.escape(str(payload.get("reason", ""))[:_REASON_LIMIT])

        await self._bot.send_message(
            self._topic_id,
            f"Оффер {offer_ref}: письмо не отправлено — {reason}. Переотправить: ✉️ на карточке.",
        )
