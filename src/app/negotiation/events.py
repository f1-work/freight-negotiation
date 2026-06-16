"""Интеграционное событие-команда ручного запуска анализа (граница процесса).

`ManualAnalysisRequested` (роль приёма нажатий bot ✉️ → роль анализа negotiation-воркера).
НЕ доменное; едет самоописываемым `EventEnvelope` прямым `XADD` в `domain_events`, в
доменный outbox/`serializers.py` НЕ попадает (ADR-0013, по образцу `OutboundMessageRequested`).
Команда (императив «прогнать сейчас»), а не факт.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from redis.asyncio import Redis

from app.platform.events.envelope import EventEnvelope, EventStreamPublisher
from domain.value_objects import ThreadId

EVT_MANUAL_ANALYSIS_REQUESTED = "ManualAnalysisRequested"


def _now_iso() -> str:
    return datetime.now(tz=UTC).isoformat()


def manual_analysis_lock_key(thread_id: ThreadId | str) -> str:
    """Ключ Redis-замка «в полёте» от дабл-сенда ✉️ (ADR-0013). Един для
    callback-хендлера (берёт `SET NX EX`) и `ManualRunUseCase` (снимает `DEL`)."""
    tid = thread_id.value if isinstance(thread_id, ThreadId) else thread_id
    return f"manual_analysis:{tid}"


@dataclass(frozen=True)
class ManualAnalysisRequested:
    thread_id: str
    occurred_at: str = field(default_factory=_now_iso)

    def to_payload(self) -> dict[str, Any]:
        return {"thread_id": self.thread_id, "occurred_at": self.occurred_at}

    @classmethod
    def from_payload(cls, p: dict[str, Any]) -> ManualAnalysisRequested:
        return cls(thread_id=p["thread_id"], occurred_at=p.get("occurred_at", ""))


async def publish_manual_analysis(
    redis: Redis,
    stream: str,
    event: ManualAnalysisRequested,
) -> None:
    """Кладёт команду в стрим самоописываемым конвертом (прямой `XADD`)."""
    envelope = EventEnvelope(
        event_id=str(uuid4()),
        event_type=EVT_MANUAL_ANALYSIS_REQUESTED,
        payload=event.to_payload(),
        occurred_at=event.occurred_at,
    )
    await EventStreamPublisher(redis, stream).publish(envelope)
