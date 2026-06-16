"""Handler `MessageAddedToThread` — зеркалирование сообщения в топик.

INBOUND → бот `customer`, OUTBOUND → бот `manager`. Идемпотентность по
`message_id`. Топик не готов → `TopicNotReadyError` (не `XACK`, передоставка),
НЕ no-op. Тред/сообщение не найдены → no-op. Внешний I/O вне `session_scope`.
"""

from __future__ import annotations

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.platform.db.engine import session_scope
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from app.telegram.links import (
    TelegramLinkRepository,
    TelegramMessageLinkRepository,
)
from app.telegram.protocols import BotClient
from domain.events import DomainEvent, MessageAddedToThread
from domain.value_objects import MessageDirection


class TopicNotReadyError(Exception):
    """Топик треда ещё не создан — событие передоставляется позже."""


class MessageAddedHandler:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        customer_bot: BotClient,
        manager_bot: BotClient,
        chat_id: int,
    ) -> None:
        self._session_factory = session_factory
        self._customer_bot = customer_bot
        self._manager_bot = manager_bot
        self._chat_id = chat_id
        self._log = structlog.get_logger(__name__)

    async def __call__(self, event: DomainEvent) -> None:
        if not isinstance(event, MessageAddedToThread):
            return

        # --- Шаг 0: уже зеркалировано? ---
        async with session_scope(self._session_factory) as session:
            existing = await TelegramMessageLinkRepository(session).get_by_message_id(
                event.message_id
            )
        if existing is not None:
            return  # no-op

        # --- Шаг 1: резолв топика ---
        async with session_scope(self._session_factory) as session:
            link = await TelegramLinkRepository(session).get_by_thread_id(event.thread_id)
        if link is None or link.message_thread_id is None:
            # Топик не готов → передоставка позже (НЕ no-op).
            raise TopicNotReadyError(f"Топик треда {event.thread_id} ещё не создан")

        # --- Шаг 2: загрузить тред + сообщение ---
        async with session_scope(self._session_factory) as session:
            thread = await SqlAlchemyThreadRepository(session).get(event.thread_id)
        if thread is None:
            self._log.info("message_added.thread_missing", thread_id=str(event.thread_id))
            return  # no-op
        message = thread.get_message_by_id(event.message_id)
        if message is None:
            self._log.info("message_added.message_missing", message_id=str(event.message_id))
            return  # no-op

        # --- Шаг 3: выбрать бота по направлению ---
        if message.direction == MessageDirection.INBOUND:
            bot, sender = self._customer_bot, "customer"
        else:
            bot, sender = self._manager_bot, "manager"

        # --- Шаг 4: отправка (внешний I/O, вне scope) ---
        topic_message_id = await bot.send_message(link.message_thread_id, message.text or "")

        # --- Шаг 5: запись мэппинга (короткий scope сразу после) ---
        async with session_scope(self._session_factory) as session:
            await TelegramMessageLinkRepository(session).add(
                message_id=event.message_id,
                chat_id=link.chat_id,
                message_thread_id=link.message_thread_id,
                topic_message_id=topic_message_id,
                sender_bot=sender,
            )
