"""Сериализация доменных событий в строки outbox и обратно (ADR-0006).

Строка outbox хранит пару `(event_type, payload)` — чистый JSON, без
Python-объектов. `event_to_outbox_row` вызывают репозитории при сохранении
агрегата (его события уходят в `outbox` той же транзакцией);
`outbox_row_to_event` — релэй и потребители при чтении.

`event_type` и ключи payload прописаны руками и не привязаны к именам классов
и полей — это стабильный wire-контракт (ADR-0006). У каждого доменного события
здесь должна быть ветка в ОБЕИХ функциях; иначе ломается round-trip. Незнакомый
тип события даёт ошибку, а не тихо пишет/читает «битую» строку.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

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


class UnknownEventTypeError(Exception):
    """Поднимается, когда событие нельзя (де)сериализовать."""


def _price_to_payload(price: OfferContextPrice) -> tuple[str | None, str | None]:
    """Раскладывает цену в пару `(amount, currency)`; пустую — в `(None, None)`."""
    amount = str(price.amount) if price.amount is not None else None
    currency = price.currency.value if price.currency is not None else None
    return amount, currency


def _price_from_payload(amount: str | None, currency: str | None) -> OfferContextPrice:
    """Собирает цену из пары; `None` в любом поле — пустая цена (VO требует обе)."""
    if amount is None or currency is None:
        return OfferContextPrice()
    return OfferContextPrice(amount=Decimal(amount), currency=Currency(currency))


def event_to_outbox_row(event: DomainEvent) -> tuple[str, dict[str, Any]]:
    """Сериализует доменное событие в кортеж `(event_type, payload)`.

    Идентификаторы кодируются как `str(uuid)`, `StrEnum` — через `.value`,
    `occurred_at` — ISO-8601. Незнакомый тип события поднимает
    `UnknownEventTypeError`.
    """
    occurred = event.occurred_at.isoformat()

    match event:
        case ThreadCreated():
            return "ThreadCreated", {
                "thread_id": str(event.thread_id),
                "offer_id": str(event.offer_id),
                "occurred_at": occurred,
            }
        case ThreadExternalIdSet():
            return "ThreadExternalIdSet", {
                "thread_id": str(event.thread_id),
                "external_thread_id": event.external_thread_id,
                "occurred_at": occurred,
            }
        case MessageAddedToThread():
            return "MessageAddedToThread", {
                "thread_id": str(event.thread_id),
                "message_id": str(event.message_id),
                "occurred_at": occurred,
            }
        case NegotiationAnalysisAdded():
            return "NegotiationAnalysisAdded", {
                "thread_id": str(event.thread_id),
                "analysis_id": str(event.analysis_id),
                "status": event.status.value,
                "occurred_at": occurred,
            }
        case OfferContextCreated():
            return "OfferContextCreated", {
                "offer_id": str(event.offer_id),
                "occurred_at": occurred,
            }
        case OfferLifecycleChanged():
            return "OfferLifecycleChanged", {
                "offer_id": str(event.offer_id),
                "old_lifecycle": event.old_lifecycle.value,
                "new_lifecycle": event.new_lifecycle.value,
                "occurred_at": occurred,
            }
        case OfferLastVerdictChanged():
            return "OfferLastVerdictChanged", {
                "offer_id": str(event.offer_id),
                # None — первый анализ оффера (вердикта ещё не было).
                "old_verdict": (event.old_verdict.value if event.old_verdict is not None else None),
                "new_verdict": event.new_verdict.value,
                "occurred_at": occurred,
            }
        case OfferOurPriceChanged():
            old_amount, old_currency = _price_to_payload(event.old_price)
            new_amount, new_currency = _price_to_payload(event.new_price)
            return "OfferOurPriceChanged", {
                "offer_id": str(event.offer_id),
                "old_amount": old_amount,
                "old_currency": old_currency,
                "new_amount": new_amount,
                "new_currency": new_currency,
                "occurred_at": occurred,
            }
        case OfferContextHoldChanged():
            return "OfferContextHoldChanged", {
                "offer_id": str(event.offer_id),
                "old_hold": event.old_hold,
                "new_hold": event.new_hold,
                "occurred_at": occurred,
            }

    raise UnknownEventTypeError(f"Нет сериализатора для события типа {type(event).__name__}")


def outbox_row_to_event(event_type: str, payload: dict[str, Any]) -> DomainEvent:
    """Обратная операция к `event_to_outbox_row`; незнакомый тип — ошибка."""
    occurred = datetime.fromisoformat(payload["occurred_at"])

    if event_type == "ThreadCreated":
        return ThreadCreated(
            occurred_at=occurred,
            thread_id=ThreadId.from_string(payload["thread_id"]),
            offer_id=OfferId.from_string(payload["offer_id"]),
        )
    if event_type == "ThreadExternalIdSet":
        return ThreadExternalIdSet(
            occurred_at=occurred,
            thread_id=ThreadId.from_string(payload["thread_id"]),
            external_thread_id=payload["external_thread_id"],
        )
    if event_type == "MessageAddedToThread":
        return MessageAddedToThread(
            occurred_at=occurred,
            thread_id=ThreadId.from_string(payload["thread_id"]),
            message_id=MessageId.from_string(payload["message_id"]),
        )
    if event_type == "NegotiationAnalysisAdded":
        return NegotiationAnalysisAdded(
            occurred_at=occurred,
            thread_id=ThreadId.from_string(payload["thread_id"]),
            analysis_id=NegotiationAnalysisId.from_string(payload["analysis_id"]),
            status=AnalysisVerdict(payload["status"]),
        )
    if event_type == "OfferContextCreated":
        return OfferContextCreated(
            occurred_at=occurred,
            offer_id=OfferId.from_string(payload["offer_id"]),
        )
    if event_type == "OfferLifecycleChanged":
        return OfferLifecycleChanged(
            occurred_at=occurred,
            offer_id=OfferId.from_string(payload["offer_id"]),
            old_lifecycle=OfferLifecycle(payload["old_lifecycle"]),
            new_lifecycle=OfferLifecycle(payload["new_lifecycle"]),
        )
    if event_type == "OfferLastVerdictChanged":
        old_verdict = payload["old_verdict"]
        return OfferLastVerdictChanged(
            occurred_at=occurred,
            offer_id=OfferId.from_string(payload["offer_id"]),
            old_verdict=AnalysisVerdict(old_verdict) if old_verdict is not None else None,
            new_verdict=AnalysisVerdict(payload["new_verdict"]),
        )
    if event_type == "OfferOurPriceChanged":
        return OfferOurPriceChanged(
            occurred_at=occurred,
            offer_id=OfferId.from_string(payload["offer_id"]),
            old_price=_price_from_payload(payload["old_amount"], payload["old_currency"]),
            new_price=_price_from_payload(payload["new_amount"], payload["new_currency"]),
        )
    if event_type == "OfferContextHoldChanged":
        return OfferContextHoldChanged(
            occurred_at=occurred,
            offer_id=OfferId.from_string(payload["offer_id"]),
            old_hold=payload["old_hold"],
            new_hold=payload["new_hold"],
        )
    raise UnknownEventTypeError(f"Нет десериализатора для события типа {event_type!r}")
