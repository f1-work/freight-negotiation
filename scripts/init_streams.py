"""Создаёт consumer-группы стрима ``domain_events`` до старта продюсеров.

``XGROUP CREATE`` с id ``$`` видит только события, опубликованные ПОСЛЕ
создания группы: опубликует продюсер раньше — эти события для группы
потеряны навсегда (ADR-0008). Однократный запуск до старта воркеров убирает
гонку порядка старта.

Идемпотентен (``BUSYGROUP`` игнорируется) — повторный запуск безвреден.
Создаёт только уже существующие группы; новые контексты дописывают свои
группы сюда по мере переноса.

Запуск::

    uv run python -m scripts.init_streams
"""

from __future__ import annotations

import asyncio

import structlog
from redis.asyncio import Redis
from redis.exceptions import ResponseError

from app.platform.config import get_settings
from app.platform.logging import configure_logging


async def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    if not settings.redis_url:
        raise SystemExit("Для init_streams задайте REDIS_URL.")
    log = structlog.get_logger("init_streams")

    groups = (
        settings.email_consumer_group_core,
        settings.email_consumer_group_outbound,
        settings.negotiation_consumer_group,
        settings.negotiation_manual_consumer_group,
        settings.telegram_consumer_group,
    )
    redis: Redis = Redis.from_url(settings.redis_url, decode_responses=True)
    try:
        for group in groups:
            try:
                await redis.xgroup_create(settings.event_stream, group, id="$", mkstream=True)
                log.info("stream.group_created", stream=settings.event_stream, group=group)
            except ResponseError as exc:
                if "BUSYGROUP" not in str(exc):
                    raise
                log.info("stream.group_exists", stream=settings.event_stream, group=group)
    finally:
        await redis.aclose()


if __name__ == "__main__":
    asyncio.run(main())
