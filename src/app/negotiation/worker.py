"""Entrypoint negotiation-воркера: `python -m app.negotiation.worker`.

Один процесс, одна `asyncio.TaskGroup`:
  - relay-loop (outbox → Redis Stream; параллельно-безопасен, `FOR UPDATE SKIP
    LOCKED`, ADR-0008);
  - consumer группы `negotiation` поверх стрима `domain_events`:
    `MessageAddedToThread` → LLM-анализ входящего → авто-ответ + авто-Hold;
    `NegotiationAnalysisAdded` → применение вердикта к офферу (ADR-0014/0018);
  - consumer группы `negotiation_manual`: ручной запуск ✉️ `ManualAnalysisRequested`
    (самоописываемый конверт → raw-реестр; тот же core анализа без гейта on_hold).

На старте: `configure_logging` → `require_negotiation` → `ensure_group`.

Конфиг — через `.env` (см. `Settings.require_negotiation`):
  OPENAI_API_KEY, OPENAI_MODEL, REDIS_URL, DATABASE_URL.

Запуск::

    docker compose up -d postgres redis
    alembic upgrade head
    python -m app.negotiation.worker
"""

from __future__ import annotations

import asyncio

import structlog
from redis.asyncio import Redis

from app.negotiation.handlers import build_negotiation_handlers
from app.negotiation.llm.analyzer import OpenAINegotiationAnalyzer
from app.negotiation.llm.client import OpenAIClient
from app.negotiation.manual import ManualRunUseCase
from app.platform.config import get_settings
from app.platform.db.engine import create_engine, create_session_factory
from app.platform.events.consumer import StreamConsumer, wrap_domain_handlers
from app.platform.events.envelope import EventStreamPublisher
from app.platform.events.relay import OutboxRelay
from app.platform.logging import configure_logging
from app.platform.runtime import run_until_shutdown


async def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    settings.require_negotiation()
    log = structlog.get_logger("negotiation.worker")

    redis: Redis = Redis.from_url(settings.redis_url, decode_responses=True)
    engine = create_engine(settings)
    session_factory = create_session_factory(engine)

    client = OpenAIClient.from_settings(settings)
    analyzer = OpenAINegotiationAnalyzer(client)

    publisher = EventStreamPublisher(redis, settings.event_stream)
    relay = OutboxRelay(
        session_factory, publisher, batch_size=settings.negotiation_relay_batch_size
    )
    consumer = StreamConsumer(
        redis,
        stream=settings.event_stream,
        group=settings.negotiation_consumer_group,
        consumer_name=settings.negotiation_consumer_name,
        handlers=wrap_domain_handlers(
            build_negotiation_handlers(session_factory, analyzer, settings)
        ),
        batch_size=settings.negotiation_relay_batch_size,
    )
    await consumer.ensure_group()

    # Ручной запуск (✉️): интеграционное событие ManualAnalysisRequested —
    # самоописываемый конверт, потому raw-реестр (без доменной десериализации),
    # отдельная группа. Гоняет тот же core анализа без гейта on_hold (ADR-0013).
    manual = ManualRunUseCase(session_factory, analyzer, settings, redis)
    manual_consumer = StreamConsumer(
        redis,
        stream=settings.event_stream,
        group=settings.negotiation_manual_consumer_group,
        consumer_name=settings.negotiation_manual_consumer_name,
        handlers=manual.registry(),
        batch_size=settings.negotiation_relay_batch_size,
    )
    await manual_consumer.ensure_group()

    log.info(
        "negotiation.worker.start",
        stream=settings.event_stream,
        group=settings.negotiation_consumer_group,
        manual_group=settings.negotiation_manual_consumer_group,
        model=settings.openai_model,
    )
    try:
        await run_until_shutdown(
            relay.run_forever(),
            consumer.run_forever(),
            manual_consumer.run_forever(),
        )
    finally:
        await client.aclose()
        await redis.aclose()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
