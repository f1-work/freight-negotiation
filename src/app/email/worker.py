"""Entrypoint email-воркера: `python -m app.email.worker`.

Один процесс, одна `asyncio.TaskGroup`:
  - relay-loop (outbox → Redis Stream; безопасен параллельно другим релэям —
    `FOR UPDATE SKIP LOCKED`, ADR-0008);
  - consumer группы `email_core` (welcome-триггер + применение результата);
  - consumer группы `email_outbound` (Gmail-отправка);
  - inbound-loop (Gmail History API → `MessageProcessingService`).

На старте: `configure_logging` → `require_email` → `ensure_group` (идемпотентно)
→ TaskGroup.

Конфиг — через `.env` (см. `Settings.require_email`): GMAIL_OAUTH_CLIENT_ID/SECRET/
REFRESH_TOKEN, GMAIL_SENDER_EMAIL, REDIS_URL, DATABASE_URL.

Запуск::

    docker compose up -d postgres redis
    alembic upgrade head            # включит 0003_gmail_inbound_raw
    python -m app.email.worker
"""

from __future__ import annotations

import asyncio

import structlog
from redis.asyncio import Redis

from app.email.core import EmailCoreHandlers
from app.email.gmail.client import GmailClient
from app.email.gmail.mapper import GmailMapper
from app.email.gmail.reader import GmailReader, StaleHistoryError
from app.email.gmail.sender import GmailSender
from app.email.inbound import InboundProcessor
from app.email.outbound import OutboundHandler
from app.platform.config import Settings, get_settings
from app.platform.db.engine import create_engine, create_session_factory
from app.platform.events.consumer import StreamConsumer
from app.platform.events.envelope import EventStreamPublisher
from app.platform.events.relay import OutboxRelay
from app.platform.logging import configure_logging
from app.platform.runtime import run_until_shutdown

HISTORY_WATERMARK_KEY = "gmail:history_id"


async def inbound_tick(
    inbound: InboundProcessor,
    reader: GmailReader,
    redis: Redis,
    settings: Settings,
) -> None:
    """Одна итерация приёма: watermark → новые письма → обработка → новый watermark.

    Вынесено из цикла, чтобы шаг был тестируемым. Перезапуск безопасен: watermark в
    Redis-ключе, продолжаем с места остановки; протухший `historyId` → full-resync.
    Идемпотентность даёт домен.
    """
    log = structlog.get_logger("email.inbound")
    watermark = await redis.get(HISTORY_WATERMARK_KEY)
    if watermark is None:
        # Первый запуск: фиксируем точку отсчёта, письма учитываем с этого момента.
        await redis.set(HISTORY_WATERMARK_KEY, await reader.current_history_id())
        return

    try:
        message_ids, new_watermark = await reader.list_added_message_ids(str(watermark))
    except StaleHistoryError:
        log.warning("email.inbound.stale_history", history_id=watermark)
        # Watermark берём ДО листинга: письмо, пришедшее во время full-resync, тогда
        # не пропадёт — оно переедет следующим History-поллом (at-least-once, дедуп
        # держит домен). Обратный порядок мог бы навсегда пропустить такое письмо.
        new_watermark = await reader.current_history_id()
        message_ids = await reader.list_recent_message_ids(settings.gmail_inbound_max_results)

    for message_id in message_ids:
        await inbound.process(message_id)
    await redis.set(HISTORY_WATERMARK_KEY, new_watermark)


async def _inbound_loop(
    inbound: InboundProcessor,
    reader: GmailReader,
    redis: Redis,
    settings: Settings,
) -> None:
    log = structlog.get_logger("email.inbound")
    while True:
        try:
            await inbound_tick(inbound, reader, redis, settings)
        except Exception:
            log.exception("email.inbound.tick_failed")
        await asyncio.sleep(settings.gmail_history_poll_interval)


async def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    settings.require_email()
    log = structlog.get_logger("email.worker")

    redis: Redis = Redis.from_url(settings.redis_url, decode_responses=True)
    engine = create_engine(settings)
    session_factory = create_session_factory(engine)

    gmail = GmailClient.from_settings(settings)
    sender = GmailSender(gmail, sender_email=settings.gmail_sender_email)
    reader = GmailReader(gmail)
    mapper = GmailMapper()

    publisher = EventStreamPublisher(redis, settings.event_stream)
    relay = OutboxRelay(session_factory, publisher, batch_size=settings.email_relay_batch_size)

    core = EmailCoreHandlers(session_factory, redis, settings)
    outbound = OutboundHandler(redis, sender, settings)
    core_consumer = StreamConsumer(
        redis,
        stream=settings.event_stream,
        group=settings.email_consumer_group_core,
        consumer_name=settings.email_consumer_name,
        handlers=core.registry(),
        batch_size=settings.email_relay_batch_size,
    )
    outbound_consumer = StreamConsumer(
        redis,
        stream=settings.event_stream,
        group=settings.email_consumer_group_outbound,
        consumer_name=settings.email_consumer_name,
        handlers=outbound.registry(),
        batch_size=settings.email_relay_batch_size,
    )
    await core_consumer.ensure_group()
    await outbound_consumer.ensure_group()

    inbound = InboundProcessor(
        session_factory, reader, mapper, our_email=settings.gmail_sender_email
    )

    log.info(
        "email.worker.start",
        stream=settings.event_stream,
        groups=[settings.email_consumer_group_core, settings.email_consumer_group_outbound],
    )
    try:
        await run_until_shutdown(
            relay.run_forever(),
            core_consumer.run_forever(),
            outbound_consumer.run_forever(),
            _inbound_loop(inbound, reader, redis, settings),
        )
    finally:
        await gmail.aclose()
        await redis.aclose()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
