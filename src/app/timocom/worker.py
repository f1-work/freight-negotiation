"""Entrypoint Timocom-воркера: `python -m app.timocom.worker`.

Один процесс, одна `asyncio.TaskGroup`:
  - relay-loop (outbox → Redis Stream; безопасен параллельно другим релэям —
    `FOR UPDATE SKIP LOCKED`, ADR-0008) — чтобы события ингеста доезжали до шины
    своими силами, без оглядки на другие процессы;
  - poll-loop (`TimocomSyncService.run_once` в цикле; сбой тика логируется и не
    валит процесс).

На старте: `configure_logging` → `require_timocom`.

Конфиг — через `.env` (см. `Settings.require_timocom`): TIMOCOM_USERNAME/PASSWORD,
REDIS_URL, DATABASE_URL; опц. TIMOCOM_API_BASE_URL, TIMOCOM_POLL_INTERVAL,
TIMOCOM_MAX_RESULTS, TIMOCOM_CONTACT_EMAIL_OVERRIDE.

Запуск::

    docker compose up -d postgres redis
    alembic upgrade head
    python -m app.timocom.worker
"""

from __future__ import annotations

import asyncio

import structlog
from redis.asyncio import Redis

from app.platform.config import get_settings
from app.platform.db.engine import create_engine, create_session_factory
from app.platform.events.envelope import EventStreamPublisher
from app.platform.events.relay import OutboxRelay
from app.platform.logging import configure_logging
from app.platform.runtime import run_until_shutdown
from app.timocom.client import TimocomClient
from app.timocom.mapper import TimocomOfferMapper
from app.timocom.sync import TimocomSyncService


async def _poll_loop(sync: TimocomSyncService, interval: float) -> None:
    log = structlog.get_logger("timocom.worker")
    while True:
        try:
            await sync.run_once()
        except Exception:
            log.exception("timocom.poll.tick_failed")
        await asyncio.sleep(interval)


async def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    settings.require_timocom()
    log = structlog.get_logger("timocom.worker")

    redis: Redis = Redis.from_url(settings.redis_url, decode_responses=True)
    engine = create_engine(settings)
    session_factory = create_session_factory(engine)

    client = TimocomClient.from_settings(settings)
    mapper = TimocomOfferMapper(contact_email_override=settings.timocom_contact_email_override)
    sync = TimocomSyncService(
        session_factory, client, mapper, max_results=settings.timocom_max_results
    )

    publisher = EventStreamPublisher(redis, settings.event_stream)
    relay = OutboxRelay(session_factory, publisher, batch_size=settings.timocom_relay_batch_size)

    log.info(
        "timocom.worker.start",
        base_url=settings.timocom_api_base_url,
        interval=settings.timocom_poll_interval,
    )
    try:
        await run_until_shutdown(
            relay.run_forever(),
            _poll_loop(sync, settings.timocom_poll_interval),
        )
    finally:
        await client.aclose()
        await redis.aclose()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
