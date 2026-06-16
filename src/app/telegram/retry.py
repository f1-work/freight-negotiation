"""`RetryingBot` — обёртка над `BotClient`, уважающая flood control.

На `TelegramRetryAfter` (Telegram просит подождать) — сон `retry_after` и
повтор, до `max_attempts`. Исчерпали попытки → пробрасываем исключение
наверх; consumer не делает `XACK` → событие передоставится позже.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TypeVar

import structlog
from aiogram.exceptions import TelegramRetryAfter
from aiogram.types import InlineKeyboardMarkup

from app.telegram.protocols import BotClient

T = TypeVar("T")


class RetryingBot(BotClient):
    def __init__(self, inner: BotClient, *, max_attempts: int = 5) -> None:
        self._inner = inner
        self._max_attempts = max_attempts
        self._log = structlog.get_logger(__name__)

    async def _retry(self, call: Callable[[], Awaitable[T]]) -> T:
        attempt = 0
        while True:
            try:
                return await call()
            except TelegramRetryAfter as exc:
                attempt += 1
                if attempt >= self._max_attempts:
                    raise
                self._log.warning(
                    "telegram.flood_control",
                    retry_after=exc.retry_after,
                    attempt=attempt,
                )
                await asyncio.sleep(exc.retry_after)

    async def create_forum_topic(self, name: str) -> int:
        return await self._retry(lambda: self._inner.create_forum_topic(name))

    async def send_message(
        self,
        message_thread_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None = None,
    ) -> int:
        return await self._retry(
            lambda: self._inner.send_message(message_thread_id, text, reply_markup)
        )

    async def pin_chat_message(self, message_thread_id: int, message_id: int) -> None:
        await self._retry(lambda: self._inner.pin_chat_message(message_thread_id, message_id))

    async def edit_forum_topic(self, message_thread_id: int, name: str) -> None:
        await self._retry(lambda: self._inner.edit_forum_topic(message_thread_id, name))

    async def edit_message_text(
        self,
        message_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None = None,
    ) -> None:
        await self._retry(lambda: self._inner.edit_message_text(message_id, text, reply_markup))

    async def edit_message_reply_markup(
        self,
        message_id: int,
        reply_markup: InlineKeyboardMarkup | None,
    ) -> None:
        await self._retry(lambda: self._inner.edit_message_reply_markup(message_id, reply_markup))

    async def delete_forum_topic(self, message_thread_id: int) -> None:
        await self._retry(lambda: self._inner.delete_forum_topic(message_thread_id))

    async def close_forum_topic(self, message_thread_id: int) -> None:
        await self._retry(lambda: self._inner.close_forum_topic(message_thread_id))
