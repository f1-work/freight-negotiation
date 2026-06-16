"""Самоисцеляющаяся правка заголовка топика — общий шаг lifecycle/verdict handler'ов.

`edit_forum_topic` зовётся ВСЕГДА, не доверяя БД-копии `link.title` как признаку
«уже актуально» (иначе при рассинхроне БД↔Telegram заголовок залипает навсегда);
`TOPIC_NOT_MODIFIED` глотается, БД-копия синхронизируется; невалидный/удалённый
топик логируется и переживается без падения, БД-копия НЕ трогается.
"""

from __future__ import annotations

import structlog
from aiogram.exceptions import TelegramBadRequest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.platform.db.engine import session_scope
from app.telegram.links import TelegramLinkRepository
from app.telegram.protocols import BotClient
from domain.value_objects import ThreadId

_log = structlog.get_logger(__name__)


async def sync_topic_title(
    bot: BotClient,
    session_factory: async_sessionmaker[AsyncSession],
    *,
    thread_id: ThreadId,
    message_thread_id: int,
    new_title: str,
) -> None:
    try:
        await bot.edit_forum_topic(message_thread_id, new_title)
    except TelegramBadRequest as exc:
        msg = str(exc).lower()
        if "not modified" in msg or "not_modified" in msg:
            pass  # TOPIC_NOT_MODIFIED: в Telegram уже верно — БД-копию синхронизируем ниже
        elif "topic_id_invalid" in msg or "not found" in msg:
            _log.info(
                "topic_title.topic_invalid",
                thread_id=str(thread_id),
                message_thread_id=message_thread_id,
            )
            return
        else:
            raise
    async with session_scope(session_factory) as session:
        await TelegramLinkRepository(session).set_title(thread_id, new_title)
