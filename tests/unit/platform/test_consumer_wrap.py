"""`wrap_domain_handlers` — адаптер typed-handler'ов поверх raw-консьюмера.

Десериализует payload в доменное событие перед вызовом; исключения (и из
десериализации, и из handler'а) пробрасывает наружу как есть — XACK-семантику
(лог, нет ack, передоставка) держит `StreamConsumer`, не адаптер.
"""

from __future__ import annotations

import pytest

from app.platform.events.consumer import wrap_domain_handlers
from app.platform.events.serializers import event_to_outbox_row
from domain.events import DomainEvent, ThreadCreated
from domain.value_objects import OfferId, ThreadId


def _thread_created() -> ThreadCreated:
    return ThreadCreated(thread_id=ThreadId.generate(), offer_id=OfferId.generate())


async def test_wrap_deserializes_payload_into_typed_event() -> None:
    seen: list[DomainEvent] = []

    async def record(event: DomainEvent) -> None:
        seen.append(event)

    event = _thread_created()
    event_type, payload = event_to_outbox_row(event)

    raw = wrap_domain_handlers({event_type: record})[event_type]
    await raw(payload)

    assert seen == [event]


async def test_wrap_propagates_handler_exception() -> None:
    async def boom(event: DomainEvent) -> None:
        raise RuntimeError("handler boom")

    event_type, payload = event_to_outbox_row(_thread_created())
    raw = wrap_domain_handlers({event_type: boom})[event_type]

    with pytest.raises(RuntimeError, match="handler boom"):
        await raw(payload)


async def test_wrap_propagates_deserialization_error() -> None:
    async def never(event: DomainEvent) -> None:
        raise AssertionError("handler не должен вызываться")

    raw = wrap_domain_handlers({"ThreadCreated": never})["ThreadCreated"]

    # Битый payload (нет thread_id/offer_id) → KeyError из десериализации.
    with pytest.raises(KeyError):
        await raw({"occurred_at": "2026-06-10T10:00:00+00:00"})
