"""Интеграционные события email-канала (граница процесса, НЕ доменные).

`OutboundMessageRequested` (email_core → email_outbound) и
`OutboundMessageSent` / `OutboundMessageFailed` (email_outbound → email_core).
Едут самоописываемым `EventEnvelope` по тому же стриму `domain_events`, но в
доменный outbox/`serializers.py` НЕ попадают (домен остаётся канал-нейтральным,
ADR-0011). Публикуются прямым `XADD`.

Единый конвейер исходящих: welcome и reply неразличимы на проводе.
`message_id` (id доменного OUTBOUND-сообщения) обязателен во всех трёх
событиях: он привязывает external_ref и несёт идемпотентность отправки.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from redis.asyncio import Redis

from app.platform.events.envelope import EventEnvelope, EventStreamPublisher

EVT_OUTBOUND_REQUESTED = "OutboundMessageRequested"
EVT_OUTBOUND_SENT = "OutboundMessageSent"
EVT_OUTBOUND_FAILED = "OutboundMessageFailed"


def _now_iso() -> str:
    return datetime.now(tz=UTC).isoformat()


@dataclass(frozen=True)
class OutboundMessageRequested:
    thread_id: str
    # id доменного сообщения (привязка external_ref + идемпотентность отправки).
    message_id: str
    to_email: str
    subject: str
    body: str
    in_reply_to: str | None = None
    references: str | None = None
    # gmail thread id для склейки цепочки (threadId); None — новая цепочка.
    external_thread_id: str | None = None
    occurred_at: str = field(default_factory=_now_iso)

    def to_payload(self) -> dict[str, Any]:
        return {
            "thread_id": self.thread_id,
            "message_id": self.message_id,
            "to_email": self.to_email,
            "subject": self.subject,
            "body": self.body,
            "in_reply_to": self.in_reply_to,
            "references": self.references,
            "external_thread_id": self.external_thread_id,
            "occurred_at": self.occurred_at,
        }

    @classmethod
    def from_payload(cls, p: dict[str, Any]) -> OutboundMessageRequested:
        return cls(
            thread_id=p["thread_id"],
            message_id=p["message_id"],
            to_email=p["to_email"],
            subject=p["subject"],
            body=p["body"],
            in_reply_to=p.get("in_reply_to"),
            references=p.get("references"),
            external_thread_id=p.get("external_thread_id"),
            occurred_at=p.get("occurred_at", ""),
        )


@dataclass(frozen=True)
class OutboundMessageSent:
    thread_id: str
    # Эхо из Requested: к какому доменному сообщению привязывать external_ref.
    message_id: str
    external_thread_id: str
    external_message_id: str
    sent_at: str
    occurred_at: str = field(default_factory=_now_iso)

    def to_payload(self) -> dict[str, Any]:
        return {
            "thread_id": self.thread_id,
            "message_id": self.message_id,
            "external_thread_id": self.external_thread_id,
            "external_message_id": self.external_message_id,
            "sent_at": self.sent_at,
            "occurred_at": self.occurred_at,
        }

    @classmethod
    def from_payload(cls, p: dict[str, Any]) -> OutboundMessageSent:
        return cls(
            thread_id=p["thread_id"],
            message_id=p["message_id"],
            external_thread_id=p["external_thread_id"],
            external_message_id=p["external_message_id"],
            sent_at=p["sent_at"],
            occurred_at=p.get("occurred_at", ""),
        )


@dataclass(frozen=True)
class OutboundMessageFailed:
    thread_id: str
    message_id: str
    reason: str
    occurred_at: str = field(default_factory=_now_iso)

    def to_payload(self) -> dict[str, Any]:
        return {
            "thread_id": self.thread_id,
            "message_id": self.message_id,
            "reason": self.reason,
            "occurred_at": self.occurred_at,
        }

    @classmethod
    def from_payload(cls, p: dict[str, Any]) -> OutboundMessageFailed:
        return cls(
            thread_id=p["thread_id"],
            message_id=p["message_id"],
            reason=p["reason"],
            occurred_at=p.get("occurred_at", ""),
        )


async def publish_email_event(
    redis: Redis,
    stream: str,
    event_type: str,
    payload: dict[str, Any],
) -> None:
    """Кладёт интеграционное событие в стрим самоописываемым конвертом."""
    envelope = EventEnvelope(
        event_id=str(uuid4()),
        event_type=event_type,
        payload=payload,
        occurred_at=str(payload.get("occurred_at", "")),
    )
    await EventStreamPublisher(redis, stream).publish(envelope)
