"""Доменные события — свершившиеся факты об изменении агрегатов.

Агрегаты записывают события через `_record`; репозиторий при сохранении
складывает их (`pull_events`) в таблицу outbox той же транзакцией и доставляет
подписчикам (ADR-0006). У каждого типа события есть ветка в сериализаторах
outbox — новое событие требует обновления сериализации и десериализации, иначе
ломается roundtrip.
"""

from __future__ import annotations

from dataclasses import KW_ONLY, dataclass, field
from datetime import UTC, datetime

from .value_objects import (
    AnalysisVerdict,
    MessageId,
    NegotiationAnalysisId,
    OfferContextPrice,
    OfferId,
    OfferLifecycle,
    ThreadId,
)


def _now() -> datetime:
    return datetime.now(tz=UTC)


@dataclass(frozen=True)
class DomainEvent:
    """Базовый класс доменного события; несёт момент возникновения `occurred_at`."""

    _: KW_ONLY
    occurred_at: datetime = field(default_factory=_now)


@dataclass(frozen=True)
class MessageAddedToThread(DomainEvent):
    """В тред добавлено сообщение — входящее или исходящее."""

    thread_id: ThreadId
    message_id: MessageId


@dataclass(frozen=True)
class ThreadCreated(DomainEvent):
    """Создан тред переговоров по офферу."""

    thread_id: ThreadId
    offer_id: OfferId


@dataclass(frozen=True)
class ThreadExternalIdSet(DomainEvent):
    """Треду присвоен внешний идентификатор переписки (например, `gmail_thread_id`)."""

    thread_id: ThreadId
    external_thread_id: str


@dataclass(frozen=True)
class OfferContextCreated(DomainEvent):
    """Создан оффер."""

    offer_id: OfferId


@dataclass(frozen=True)
class OfferLifecycleChanged(DomainEvent):
    """Сменился жизненный цикл оффера; несёт старое и новое значения."""

    offer_id: OfferId
    old_lifecycle: OfferLifecycle
    new_lifecycle: OfferLifecycle


@dataclass(frozen=True)
class OfferLastVerdictChanged(DomainEvent):
    """Сменился вердикт последнего анализа оффера; `old_verdict=None` — первый анализ."""

    offer_id: OfferId
    old_verdict: AnalysisVerdict | None
    new_verdict: AnalysisVerdict


@dataclass(frozen=True)
class OfferOurPriceChanged(DomainEvent):
    """Сменилась наша цена по офферу; несёт старую и новую цены."""

    offer_id: OfferId
    old_price: OfferContextPrice
    new_price: OfferContextPrice


@dataclass(frozen=True)
class OfferContextHoldChanged(DomainEvent):
    """Оффер поставлен на паузу или снят с неё."""

    offer_id: OfferId
    old_hold: bool
    new_hold: bool


@dataclass(frozen=True)
class NegotiationAnalysisAdded(DomainEvent):
    """В тред добавлен результат LLM-анализа; несёт вердикт анализа."""

    thread_id: ThreadId
    analysis_id: NegotiationAnalysisId
    status: AnalysisVerdict
