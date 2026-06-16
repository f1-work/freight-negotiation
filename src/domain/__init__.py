"""Доменный слой: чистая модель переговоров по грузовым офферам.

Реэкспортирует публичные имена подмодулей — агрегаты, сущности, value
object'ы, события, исключения, порты и сервисы. Зависимостей на
инфраструктуру (ORM, HTTP, брокеры) здесь нет и быть не должно.
"""

from .aggregates import AggregateRoot, OfferContext, Thread
from .entities import IncomingMessage, Message, NegotiationAnalysis
from .events import (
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
from .exceptions import (
    DomainError,
    DomainValidationError,
    InvalidMessageError,
    MessageNotFoundError,
    OurPriceRequiredError,
    ThreadAlreadyAttachedError,
)
from .ports import NegotiationAnalyzer, ThreadRepository
from .services import (
    MessageProcessingService,
    ProcessingOutcome,
)
from .value_objects import (
    AnalysisVerdict,
    CargoInfo,
    Currency,
    Customer,
    ExternalMessageRef,
    MessageDirection,
    MessageId,
    MessageSource,
    NegotiationAnalysisId,
    NegotiationPrice,
    OfferContact,
    OfferContextPrice,
    OfferId,
    OfferLifecycle,
    ProcessingResult,
    RoutePoint,
    ThreadId,
    TimocomId,
    UUIDIdentity,
    VehicleBody,
    VehicleEquipment,
    VehicleProperties,
    VehicleSwapBody,
    VehicleType,
)

__all__ = [
    # aggregates
    "AggregateRoot",
    "OfferContext",
    "Thread",
    # entities
    "IncomingMessage",
    "Message",
    "NegotiationAnalysis",
    # value objects
    "AnalysisVerdict",
    "CargoInfo",
    "Currency",
    "Customer",
    "ExternalMessageRef",
    "MessageDirection",
    "MessageId",
    "MessageSource",
    "NegotiationAnalysisId",
    "NegotiationPrice",
    "OfferContact",
    "OfferContextPrice",
    "OfferId",
    "OfferLifecycle",
    "ProcessingResult",
    "RoutePoint",
    "ThreadId",
    "TimocomId",
    "UUIDIdentity",
    "VehicleBody",
    "VehicleEquipment",
    "VehicleProperties",
    "VehicleSwapBody",
    "VehicleType",
    # events
    "DomainEvent",
    "MessageAddedToThread",
    "NegotiationAnalysisAdded",
    "OfferContextCreated",
    "OfferContextHoldChanged",
    "OfferLastVerdictChanged",
    "OfferLifecycleChanged",
    "OfferOurPriceChanged",
    "ThreadCreated",
    "ThreadExternalIdSet",
    # exceptions
    "DomainError",
    "DomainValidationError",
    "InvalidMessageError",
    "MessageNotFoundError",
    "OurPriceRequiredError",
    "ThreadAlreadyAttachedError",
    # services & ports
    "MessageProcessingService",
    "NegotiationAnalyzer",
    "ProcessingOutcome",
    "ThreadRepository",
]
