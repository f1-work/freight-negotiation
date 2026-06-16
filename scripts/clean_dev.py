"""Чистит dev-окружение: Telegram-топики прошлого прогона + данные БД.

Сначала удаляет топики в Telegram (по ``telegram_links``, ботом ``system``),
затем делает ordered delete БД: ``DELETE threads`` (каскадит messages/
analyses/telegram_links/telegram_message_links) → ``DELETE offer_contexts``
→ ``TRUNCATE outbox``. Порядок важен — Telegram чистится по
``telegram_links``, пока они ещё есть в БД; без этого следующий прогон
плодит дубликаты топиков.

Запуск (конфиг из ``.env`` / окружения, нужны Telegram-креды)::

    uv run python -m scripts.clean_dev
"""

from __future__ import annotations

import asyncio

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.platform.config import Settings, get_settings
from app.platform.db.engine import (
    create_engine,
    create_session_factory,
    session_scope,
)
from app.platform.logging import configure_logging
from app.telegram.clients import build_bots
from app.telegram.links import TelegramLinkRepository
from app.telegram.protocols import BotClient

_log = structlog.get_logger("clean_dev")


async def cleanup_telegram(
    session_factory: async_sessionmaker[AsyncSession],
    bot: BotClient,
) -> int:
    """Удаляет топики предыдущего прогона (по telegram_links). Best-effort."""
    async with session_scope(session_factory) as session:
        links = await TelegramLinkRepository(session).list_all()

    deleted = 0
    for link in links:
        if link.message_thread_id is None:
            continue
        try:
            await bot.delete_forum_topic(link.message_thread_id)
            deleted += 1
        except Exception as exc:
            _log.warning(
                "clean.topic_delete_failed",
                message_thread_id=link.message_thread_id,
                error=str(exc),
            )
    return deleted


async def cleanup_database(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Ordered delete: threads → offer_contexts → outbox.

    Удаление треда каскадит messages/analyses/telegram_links/
    telegram_message_links; offer→thread остаётся RESTRICT (треды уже сняты).
    """
    async with session_scope(session_factory) as session:
        await session.execute(text("DELETE FROM threads"))
        await session.execute(text("DELETE FROM offer_contexts"))
        await session.execute(text("TRUNCATE outbox"))


async def cleanup_all(
    session_factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    """Полная очистка: удалить топики в Telegram, затем офферы/треды/сообщения
    из БД. Порядок важен — Telegram чистим по telegram_links, пока они ещё есть."""
    bots = build_bots(settings)
    try:
        deleted = await cleanup_telegram(session_factory, bots.system)
        _log.info("clean.telegram_cleaned", topics=deleted)
    finally:
        await bots.close()
    await cleanup_database(session_factory)
    _log.info("clean.db_cleaned")


async def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    settings.require_telegram()

    engine = create_engine(settings)
    session_factory = create_session_factory(engine)
    try:
        await cleanup_all(session_factory, settings)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
