"""Сборка трёх send-only ботов зеркала из `Settings`.

Все три — только отправляют (без polling/Dispatcher). `system` шлёт
HTML-карточку, поэтому его `parse_mode=HTML`; `manager`/`customer` шлют
сырой текст сообщений — без `parse_mode`, чтобы не экранировать контент.

`AiogramBotClient` реализует структурный `BotClient` (handler'ы зависят от
протокола, не от aiogram). Поверх — `RetryingBot` (flood control).
"""

from __future__ import annotations

from dataclasses import dataclass

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import InlineKeyboardMarkup

from app.platform.config import Settings
from app.telegram.protocols import BotClient
from app.telegram.retry import RetryingBot


@dataclass
class AiogramBotClient(BotClient):
    """Реализация `BotClient` поверх aiogram `Bot` с фиксированным чатом."""

    bot: Bot
    chat_id: int

    async def create_forum_topic(self, name: str) -> int:
        topic = await self.bot.create_forum_topic(self.chat_id, name=name)
        return topic.message_thread_id

    async def send_message(
        self,
        message_thread_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None = None,
    ) -> int:
        msg = await self.bot.send_message(
            self.chat_id,
            text,
            message_thread_id=message_thread_id,
            reply_markup=reply_markup,
        )
        return msg.message_id

    async def pin_chat_message(self, message_thread_id: int, message_id: int) -> None:
        await self.bot.pin_chat_message(self.chat_id, message_id, disable_notification=True)

    async def edit_forum_topic(self, message_thread_id: int, name: str) -> None:
        await self.bot.edit_forum_topic(self.chat_id, message_thread_id, name=name)

    async def edit_message_text(
        self,
        message_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None = None,
    ) -> None:
        await self.bot.edit_message_text(
            text=text,
            chat_id=self.chat_id,
            message_id=message_id,
            reply_markup=reply_markup,
        )

    async def edit_message_reply_markup(
        self,
        message_id: int,
        reply_markup: InlineKeyboardMarkup | None,
    ) -> None:
        await self.bot.edit_message_reply_markup(
            chat_id=self.chat_id,
            message_id=message_id,
            reply_markup=reply_markup,
        )

    async def delete_forum_topic(self, message_thread_id: int) -> None:
        await self.bot.delete_forum_topic(self.chat_id, message_thread_id)

    async def close_forum_topic(self, message_thread_id: int) -> None:
        await self.bot.close_forum_topic(self.chat_id, message_thread_id)


@dataclass
class MirrorBots:
    system: BotClient
    manager: BotClient
    customer: BotClient
    # Сырые aiogram-боты — для стартовой проверки прав и закрытия сессий.
    system_raw: Bot
    manager_raw: Bot
    customer_raw: Bot

    async def close(self) -> None:
        for raw in (self.system_raw, self.manager_raw, self.customer_raw):
            await raw.session.close()


def build_bots(settings: Settings) -> MirrorBots:
    system_raw = Bot(
        settings.telegram_system_bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    manager_raw = Bot(settings.telegram_manager_bot_token)
    customer_raw = Bot(settings.telegram_customer_bot_token)

    chat_id = settings.telegram_chat_id
    return MirrorBots(
        system=RetryingBot(AiogramBotClient(system_raw, chat_id)),
        manager=RetryingBot(AiogramBotClient(manager_raw, chat_id)),
        customer=RetryingBot(AiogramBotClient(customer_raw, chat_id)),
        system_raw=system_raw,
        manager_raw=manager_raw,
        customer_raw=customer_raw,
    )
