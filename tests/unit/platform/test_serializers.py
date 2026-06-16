"""Round-trip сериализации доменных событий через outbox-строку (ADR-0006).

`event_to_outbox_row` → `outbox_row_to_event` обязан восстановить исходное
событие для каждого типа; здесь же фиксируются ключевые поля payload'а.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from app.platform.events.serializers import (
    UnknownEventTypeError,
    event_to_outbox_row,
    outbox_row_to_event,
)
from domain.events import (
    DomainEvent,
    MessageAddedToThread,
    NegotiationAnalysisAdded,
    OfferContextCreated,
    OfferContextHoldChanged,
    OfferLastVerdictChanged,
    OfferLifecycleChanged,
    OfferOurPriceChanged,
    ThreadCreated,
    ThreadExternalIdSet,
)
from domain.value_objects import (
    AnalysisVerdict,
    Currency,
    MessageId,
    NegotiationAnalysisId,
    OfferContextPrice,
    OfferId,
    OfferLifecycle,
    ThreadId,
)

_OCCURRED = datetime(2026, 6, 6, 12, 0, tzinfo=UTC)


def _events() -> list[DomainEvent]:
    return [
        ThreadCreated(thread_id=ThreadId.generate(), offer_id=OfferId.generate()),
        ThreadExternalIdSet(thread_id=ThreadId.generate(), external_thread_id="gmail-x"),
        MessageAddedToThread(thread_id=ThreadId.generate(), message_id=MessageId.generate()),
        NegotiationAnalysisAdded(
            thread_id=ThreadId.generate(),
            analysis_id=NegotiationAnalysisId.generate(),
            status=AnalysisVerdict.PRICE_NEGOTIATION,
        ),
        OfferContextCreated(offer_id=OfferId.generate()),
        OfferLifecycleChanged(
            offer_id=OfferId.generate(),
            old_lifecycle=OfferLifecycle.ACTIVE,
            new_lifecycle=OfferLifecycle.ACCEPTED,
        ),
        OfferLastVerdictChanged(
            offer_id=OfferId.generate(),
            old_verdict=None,
            new_verdict=AnalysisVerdict.ACCEPTED,
        ),
        OfferOurPriceChanged(
            offer_id=OfferId.generate(),
            old_price=OfferContextPrice(),
            new_price=OfferContextPrice(amount=Decimal("1100.50"), currency=Currency.EUR),
        ),
        OfferContextHoldChanged(offer_id=OfferId.generate(), old_hold=True, new_hold=False),
    ]


@pytest.mark.parametrize("event", _events(), ids=lambda e: type(e).__name__)
def test_roundtrip_restores_event(event: DomainEvent) -> None:
    event_type, payload = event_to_outbox_row(event)
    assert payload["occurred_at"]  # occurred_at присутствует у каждого payload

    restored = outbox_row_to_event(event_type, payload)
    assert restored == event


def test_our_price_payload_encodes_decimal_as_string() -> None:
    event = OfferOurPriceChanged(
        offer_id=OfferId.generate(),
        old_price=OfferContextPrice(),
        new_price=OfferContextPrice(amount=Decimal("1100.50"), currency=Currency.EUR),
        occurred_at=_OCCURRED,
    )
    _, payload = event_to_outbox_row(event)
    assert payload["old_amount"] is None
    assert payload["old_currency"] is None
    assert payload["new_amount"] == "1100.50"
    assert payload["new_currency"] == "EUR"


def test_last_verdict_payload_keeps_none_first_verdict() -> None:
    event = OfferLastVerdictChanged(
        offer_id=OfferId.generate(),
        old_verdict=None,
        new_verdict=AnalysisVerdict.DECLINED,
    )
    _, payload = event_to_outbox_row(event)
    assert payload["old_verdict"] is None
    assert payload["new_verdict"] == "declined"


def test_serialize_unknown_event_raises() -> None:
    class _Alien(DomainEvent):
        pass

    with pytest.raises(UnknownEventTypeError):
        event_to_outbox_row(_Alien())


def test_deserialize_unknown_event_type_raises() -> None:
    with pytest.raises(UnknownEventTypeError):
        outbox_row_to_event("NoSuchEvent", {"occurred_at": _OCCURRED.isoformat()})
