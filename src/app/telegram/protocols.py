"""Структурный контракт Telegram-клиента для зеркала.

Handler'ы зависят от этого `Protocol`, а не от aiogram напрямую — поэтому
их можно гонять с fake-ботом в тестах без сети. Реальная реализация —
`app/telegram/clients.py` (оборачивает aiogram `Bot` + фиксированный `chat_id`).

`chat_id` связан в самом клиенте (чат один на процесс), поэтому методы его
не принимают. Возвращаемые id — внешние Telegram-handle (невосстановимы,
их и чекпоинтим).
"""

from __future__ import annotations

from typing import Protocol

from aiogram.types import InlineKeyboardMarkup


class BotClient(Protocol):
    async def create_forum_topic(self, name: str) -> int:
        """Создаёт форумный топик; возвращает `message_thread_id`."""
        ...

    async def send_message(
        self,
        message_thread_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None = None,
    ) -> int:
        """Шлёт сообщение в топик; возвращает id сообщения в чате.

        `reply_markup` — опциональный inline-ряд кнопок (ряд управления карточки
        добавляется со стороны управления).
        """
        ...

    async def pin_chat_message(self, message_thread_id: int, message_id: int) -> None:
        """Закрепляет сообщение в топике (без уведомления)."""
        ...

    async def edit_forum_topic(self, message_thread_id: int, name: str) -> None:
        """Переименовывает форумный топик (авто-правка заголовка по статусу)."""
        ...

    async def edit_message_text(
        self,
        message_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None = None,
    ) -> None:
        """Перерисовывает сообщение (правка карточки). `reply_markup` обязателен, если у
        сообщения есть кнопки: Telegram `editMessageText` без него СБРАСЫВАЕТ клавиатуру."""
        ...

    async def edit_message_reply_markup(
        self,
        message_id: int,
        reply_markup: InlineKeyboardMarkup | None,
    ) -> None:
        """Правит только inline-кнопки сообщения (иконка Hold ⏸↔▶)."""
        ...

    async def delete_forum_topic(self, message_thread_id: int) -> None:
        """Удаляет форумный топик (используется dev-очисткой)."""
        ...

    async def close_forum_topic(self, message_thread_id: int) -> None:
        """Закрывает (НЕ удаляет) форумный топик — вердикт ❌ Decline (ADR-0014)."""
        ...
