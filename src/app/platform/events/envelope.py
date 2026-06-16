"""Мост outbox → Redis Stream и конверт события (envelope).

Транспортный контракт между релэем (producer) и потребителем. Self-describing
envelope `{event_id, event_type, payload, occurred_at}` кладётся в стрим
`domain_events` (ADR-0008). `event_id` = id строки outbox — универсальный ключ
дедупа для потребителей без естественного ключа.

Redis-клиент создаётся с `decode_responses=True`, поэтому поля стрима — строки;
`payload` несёт JSON доменного payload'а.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, cast

from redis.asyncio import Redis


@dataclass(frozen=True)
class EventEnvelope:
    event_id: str
    event_type: str
    payload: dict[str, Any]
    occurred_at: str

    @classmethod
    def from_stream_fields(cls, fields: dict[str, str]) -> EventEnvelope:
        return cls(
            event_id=fields["event_id"],
            event_type=fields["event_type"],
            payload=json.loads(fields["payload"]),
            occurred_at=fields["occurred_at"],
        )

    def to_stream_fields(self) -> dict[str, str]:
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "payload": json.dumps(self.payload, ensure_ascii=False),
            "occurred_at": self.occurred_at,
        }


class EventStreamPublisher:
    """Публикует конверт события в Redis Stream через `XADD`."""

    def __init__(self, redis: Redis, stream: str) -> None:
        self._redis = redis
        self._stream = stream

    async def publish(self, envelope: EventEnvelope) -> None:
        # Поля стрима — строки; xadd в стабах redis-py типизирован шире/инвариантно.
        fields = cast("dict[Any, Any]", envelope.to_stream_fields())
        await self._redis.xadd(self._stream, fields)
