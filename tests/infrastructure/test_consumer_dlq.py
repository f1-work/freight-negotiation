"""Poison-сообщение не блокирует consumer-группу (реальный Redis, ADR-0008).

Упавший handler оставляет сообщение в PEL; перманентно падающее «poison»
бесконечно крутило бы стартовый дренаж pending, не пропуская consumer к новым
событиям. После `max_deliveries` доставок сообщение паркуется в DLQ-стрим
(`<stream>:dlq`) с ack'ом, остальные обрабатываются; pending повторяется и в
рантайме (`pending_retry_interval`), не только на старте.
"""

from __future__ import annotations

import asyncio
from typing import Any

from redis.asyncio import Redis

from app.platform.events.consumer import StreamConsumer
from app.platform.events.envelope import EventEnvelope, EventStreamPublisher

STREAM = "domain_events"
GROUP = "test_dlq"
DLQ = f"{STREAM}:dlq"


def _make_consumer(
    redis_client: Redis,
    handlers: dict[str, Any],
    **kwargs: Any,
) -> StreamConsumer:
    return StreamConsumer(
        redis_client,
        stream=STREAM,
        group=GROUP,
        consumer_name="test",
        handlers=handlers,
        block_ms=50,
        **kwargs,
    )


async def test_poison_message_parked_to_dlq_and_consumer_continues(
    redis_client: Redis,
) -> None:
    processed: list[dict[str, Any]] = []

    async def failing(payload: dict[str, Any]) -> None:
        raise RuntimeError("boom")

    async def ok(payload: dict[str, Any]) -> None:
        processed.append(payload)

    consumer = _make_consumer(redis_client, {"Poison": failing, "Good": ok}, max_deliveries=3)
    await consumer.ensure_group()

    publisher = EventStreamPublisher(redis_client, STREAM)
    await publisher.publish(
        EventEnvelope(event_id="1", event_type="Poison", payload={"n": 1}, occurred_at="")
    )
    await publisher.publish(
        EventEnvelope(event_id="2", event_type="Good", payload={"n": 2}, occurred_at="")
    )

    # 1-й run_once: обе записи прочитаны; Good обработан, Poison — доставка №1.
    # 2-й run_once: дренаж pending докручивает Poison до max_deliveries и паркует.
    await consumer.run_once()
    await consumer.run_once()

    # Good обработан, хотя Poison стоял в стриме раньше него.
    assert processed == [{"n": 2}]

    # Poison запаркован: PEL пуст, consumer не заблокирован.
    pending = await redis_client.xpending(STREAM, GROUP)
    assert pending["pending"] == 0

    # В DLQ ровно один конверт с исходными полями и диагностикой.
    entries = await redis_client.xrange(DLQ)
    assert len(entries) == 1
    fields = entries[0][1]
    assert fields["event_type"] == "Poison"
    assert fields["group"] == GROUP
    assert "boom" in fields["error"]


async def test_malformed_envelope_is_parked_not_crashing_consumer(
    redis_client: Redis,
) -> None:
    """Битый payload (не-JSON) — тоже poison: паркуется, а не роняет процесс."""
    consumer = _make_consumer(redis_client, {}, max_deliveries=2)
    await consumer.ensure_group()

    await redis_client.xadd(
        STREAM,
        {"event_id": "x", "event_type": "Broken", "payload": "{не json", "occurred_at": ""},
    )

    await consumer.run_once()
    await consumer.run_once()

    pending = await redis_client.xpending(STREAM, GROUP)
    assert pending["pending"] == 0
    entries = await redis_client.xrange(DLQ)
    assert len(entries) == 1
    assert entries[0][1]["event_type"] == "Broken"


async def test_transient_failure_retried_in_runtime_without_restart(
    redis_client: Redis,
) -> None:
    attempts: list[int] = []
    succeeded = asyncio.Event()

    async def flaky(payload: dict[str, Any]) -> None:
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("transient")
        succeeded.set()

    consumer = _make_consumer(
        redis_client,
        {"Evt": flaky},
        max_deliveries=10,
        pending_retry_interval=0.1,
    )
    await consumer.ensure_group()
    publisher = EventStreamPublisher(redis_client, STREAM)
    await publisher.publish(
        EventEnvelope(event_id="1", event_type="Evt", payload={}, occurred_at="")
    )

    task = asyncio.create_task(consumer.run_forever())
    try:
        async with asyncio.timeout(5):
            # Повтор должен случиться в рантайме (без рестарта run_forever)
            # и завершиться ack'ом — PEL пустеет.
            await succeeded.wait()
            # Опрос внешнего состояния (Redis PEL) — Event здесь невозможен.
            while (await redis_client.xpending(STREAM, GROUP))["pending"] > 0:  # noqa: ASYNC110
                await asyncio.sleep(0.05)
    finally:
        task.cancel()

    assert len(attempts) == 2
    assert await redis_client.xrange(DLQ) == []
