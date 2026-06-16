"""Self-report в лог: застрявший consumer и бэклог outbox видны снаружи.

Единственная телеметрия проекта — структурный лог; без этих строк зависшее
сообщение в PEL или копящийся outbox не видны никак, кроме ручного похода
в Redis/БД. Здоровое состояние — тишина (нет строк, нечего фильтровать).
"""

from __future__ import annotations

from typing import Any

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from structlog.testing import capture_logs

from app.platform.db.engine import create_session_factory, session_scope
from app.platform.events.consumer import StreamConsumer
from app.platform.events.envelope import EventEnvelope, EventStreamPublisher
from app.platform.events.relay import OutboxRelay
from app.platform.persistence.models import OutboxEventModel

STREAM = "domain_events"
GROUP = "test_report"


async def test_consumer_reports_pending_and_dlq(redis_client: Redis) -> None:
    async def failing(payload: dict[str, Any]) -> None:
        raise RuntimeError("boom")

    consumer = StreamConsumer(
        redis_client,
        stream=STREAM,
        group=GROUP,
        consumer_name="test",
        handlers={"Evt": failing},
        block_ms=50,
        max_deliveries=10,
    )
    await consumer.ensure_group()

    # Здоровая группа молчит.
    with capture_logs() as logs:
        await consumer.report_health()
    assert not any(e["event"] == "consumer.self_report" for e in logs)

    await EventStreamPublisher(redis_client, STREAM).publish(
        EventEnvelope(event_id="1", event_type="Evt", payload={}, occurred_at="")
    )
    await consumer.run_once()  # упал → сообщение зависло в PEL

    with capture_logs() as logs:
        await consumer.report_health()
    reports = [e for e in logs if e["event"] == "consumer.self_report"]
    assert len(reports) == 1
    assert reports[0]["pending"] == 1
    assert reports[0]["group"] == GROUP


async def test_relay_reports_unsent_backlog(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    relay = OutboxRelay(sf, publisher=None, batch_size=10)  # type: ignore[arg-type]

    with capture_logs() as logs:
        await relay.report_health()
    assert not any(e["event"] == "outbox.self_report" for e in logs)

    async with session_scope(sf) as session:
        session.add(OutboxEventModel(event_type="Stub", payload={}))

    with capture_logs() as logs:
        await relay.report_health()
    reports = [e for e in logs if e["event"] == "outbox.self_report"]
    assert len(reports) == 1
    assert reports[0]["unsent"] == 1
