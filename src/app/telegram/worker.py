"""Entrypoint бот-процесса зеркала: `python -m app.telegram.worker`.

Один процесс, одна `asyncio.TaskGroup`: relay-loop (outbox → Redis Stream) и
stream-consumer (Redis → handler'ы). Все три бота — send-only; polling
апдейтов НЕ запускается (приём нажатий/команд добавляется со стороны
управления). На старте: `configure_logging` → проверка прав (warning, не
fail-fast) → `XGROUP CREATE` (идемпотентно).

Предпосылки (один раз, вручную):
  1. Создать трёх ботов у @BotFather: `system`, `manager`, `customer`.
  2. Создать супергруппу-форум (topics включены), узнать `chat_id`.
  3. Добавить всех троих в группу: `system` — администратор с правами
     управлять топиками и закреплять; `manager`/`customer` — право писать
     в топики.

Конфиг — через `.env` (см. `Settings.require_telegram`):
  TELEGRAM_SYSTEM_BOT_TOKEN, TELEGRAM_MANAGER_BOT_TOKEN,
  TELEGRAM_CUSTOMER_BOT_TOKEN, TELEGRAM_CHAT_ID, REDIS_URL, DATABASE_URL.

Запуск::

    docker compose up -d postgres redis   # инфраструктура
    alembic upgrade head                   # применит миграции (вкл. 0004_telegram_mirror)
    python -m app.telegram.worker          # сам процесс зеркала

Держать запущенным, пока в систему поступают офферы (поллер TimoCom):
именно этот процесс материализует топики и зеркалит переписку.
"""

from __future__ import annotations

import asyncio

import structlog
from redis.asyncio import Redis

from app.platform.config import get_settings
from app.platform.db.engine import create_engine, create_session_factory
from app.platform.events.consumer import StreamConsumer, wrap_domain_handlers
from app.platform.events.envelope import EventStreamPublisher
from app.platform.events.relay import OutboxRelay
from app.platform.logging import configure_logging
from app.platform.runtime import run_until_shutdown
from app.telegram.clients import build_bots
from app.telegram.handlers import build_handlers
from app.telegram.handlers.outbound_failed import OutboundFailedPoster
from app.telegram.permissions import check_permissions


async def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    settings.require_telegram()
    log = structlog.get_logger("telegram.worker")

    redis: Redis = Redis.from_url(settings.redis_url, decode_responses=True)
    engine = create_engine(settings)
    session_factory = create_session_factory(engine)

    bots = build_bots(settings)
    await check_permissions(bots, settings.telegram_chat_id)

    publisher = EventStreamPublisher(redis, settings.event_stream)
    relay = OutboxRelay(session_factory, publisher, batch_size=settings.telegram_relay_batch_size)
    handlers = wrap_domain_handlers(build_handlers(session_factory, bots, settings))
    # Интеграционное событие email-канала: конверт самоописываемый, raw-handler
    # без доменной десериализации; имя события — литералом (ADR-0011).
    handlers["OutboundMessageFailed"] = OutboundFailedPoster(
        session_factory,
        bots.system,
        chat_id=settings.telegram_chat_id,
        topic_id=settings.telegram_system_topic_id,
    )
    consumer = StreamConsumer(
        redis,
        stream=settings.event_stream,
        group=settings.telegram_consumer_group,
        consumer_name=settings.telegram_consumer_name,
        handlers=handlers,
        batch_size=settings.telegram_relay_batch_size,
    )
    await consumer.ensure_group()

    log.info(
        "telegram.worker.start",
        stream=settings.event_stream,
        group=settings.telegram_consumer_group,
    )
    try:
        await run_until_shutdown(
            relay.run_forever(),
            consumer.run_forever(),
        )
    finally:
        await bots.close()
        await redis.aclose()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
