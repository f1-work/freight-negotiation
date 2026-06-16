"""Транспорт Redis Streams: ensure_group идемпотентна; ack-after-success;
событие не из реестра подтверждается как no-op (реальный Redis, без PG)."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from redis.asyncio import Redis

from app.platform.events.consumer import StreamConsumer, wrap_domain_handlers
from app.platform.events.envelope import EventEnvelope, EventStreamPublisher
from domain.events import DomainEvent, ThreadCreated

STREAM = "domain_events"
GROUP = "test_transport"


def _envelope(event_type: str, payload: dict[str, str]) -> EventEnvelope:
    now = datetime.now(tz=UTC).isoformat()
    return EventEnvelope(
        event_id=str(uuid4()),
        event_type=event_type,
        payload={**payload, "occurred_at": now},
        occurred_at=now,
    )


async def test_ensure_group_is_idempotent(redis_client: Redis) -> None:
    consumer = StreamConsumer(
        redis_client, stream=STREAM, group=GROUP, consumer_name="t", handlers={}
    )
    await consumer.ensure_group()
    await consumer.ensure_group()  # BUSYGROUP — не падаем


async def test_handled_event_is_acked_after_success(redis_client: Redis) -> None:
    seen: list[DomainEvent] = []

    async def record(event: DomainEvent) -> None:
        seen.append(event)

    consumer = StreamConsumer(
        redis_client,
        stream=STREAM,
        group=GROUP,
        consumer_name="t",
        handlers=wrap_domain_handlers({"ThreadCreated": record}),
    )
    await consumer.ensure_group()

    publisher = EventStreamPublisher(redis_client, STREAM)
    await publisher.publish(
        _envelope(
            "ThreadCreated",
            {"thread_id": str(uuid4()), "offer_id": str(uuid4())},
        )
    )

    await consumer.run_once()

    assert len(seen) == 1
    assert isinstance(seen[0], ThreadCreated)
    pending = await redis_client.xpending(STREAM, GROUP)
    assert pending["pending"] == 0


async def test_unregistered_event_type_is_acked_as_noop(
    redis_client: Redis,
) -> None:
    seen: list[DomainEvent] = []

    async def record(event: DomainEvent) -> None:
        seen.append(event)

    consumer = StreamConsumer(
        redis_client,
        stream=STREAM,
        group=GROUP,
        consumer_name="t",
        handlers=wrap_domain_handlers({"ThreadCreated": record}),
    )
    await consumer.ensure_group()

    publisher = EventStreamPublisher(redis_client, STREAM)
    await publisher.publish(_envelope("OfferContextCreated", {"offer_id": str(uuid4())}))

    await consumer.run_once()

    assert seen == []  # не наш тип — handler не вызывался
    pending = await redis_client.xpending(STREAM, GROUP)
    assert pending["pending"] == 0  # но подтверждён (no-op)
