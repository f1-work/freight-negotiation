"""Value object'ы и перечисления домена.

Неизменяемые значения без идентичности: идентификаторы, статусы, цена,
маршрут, груз и справочники транспорта TimoCom. Валидация выполняется в
`__post_init__` — некорректное значение не может существовать.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Self
from uuid import UUID, uuid4

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ---------------------------------------------------------------------------
# Перечисления — общие
# ---------------------------------------------------------------------------


class MessageSource(StrEnum):
    """Канал-источник внешнего сообщения."""

    TELEGRAM = "telegram"
    EMAIL = "email"


class MessageDirection(StrEnum):
    """Направление сообщения относительно системы."""

    INBOUND = "inbound"
    OUTBOUND = "outbound"


class OfferLifecycle(StrEnum):
    """Жизненный цикл переговоров по офферу (ADR-0018).

    Маленькая state machine: оффер активен, пока переговоры не завершены
    вердиктом — LLM (`OfferContext.apply_verdict`) или менеджера
    (`OfferContext.accept` / `decline`). Терминальные состояния — точка
    невозврата для автоматики; между ними оффер переводит только явная
    команда менеджера.
    """

    ACTIVE = "active"
    ACCEPTED = "accepted"
    DECLINED = "declined"

    @property
    def is_terminal(self) -> bool:
        """True, если переговоры завершены."""
        return self is not OfferLifecycle.ACTIVE


class AnalysisVerdict(StrEnum):
    """Вердикт LLM-анализа входящего письма.

    Классификация последнего письма, не состояние оффера: на оффере хранится
    как проекция `OfferContext.last_verdict`, жизненным циклом управляет
    `OfferLifecycle` (ADR-0018). Вердикты из `lifecycle_target` дополнительно
    завершают переговоры.
    """

    ACCEPTED = "accepted"
    DECLINED = "declined"
    STILL_AVAILABLE = "still_available"
    NEED_INFO = "need_info"
    PRICE_NEGOTIATION = "price_negotiation"
    PRICE_REJECTED = "price_rejected"
    UNCLEAR = "unclear"
    AUTO_REPLY = "auto_reply"
    IRRELEVANT = "irrelevant"

    @property
    def lifecycle_target(self) -> OfferLifecycle | None:
        """Терминальный lifecycle, в который вердикт переводит оффер; None — не переводит."""
        return _VERDICT_LIFECYCLE.get(self)

    @property
    def is_terminal(self) -> bool:
        """True для вердиктов, завершающих переговоры (см. `lifecycle_target`)."""
        return self in _VERDICT_LIFECYCLE


# Явный маппинг «вердикт → терминальный lifecycle» вместо совпадения строковых
# значений: новый вердикт не может молча получить власть завершать переговоры.
# IRRELEVANT сюда сознательно не входит — ошибочный вердикт LLM не должен сам
# хоронить оффер; он гасится через авто-Hold (ADR-0018).
_VERDICT_LIFECYCLE: dict[AnalysisVerdict, OfferLifecycle] = {
    AnalysisVerdict.ACCEPTED: OfferLifecycle.ACCEPTED,
    AnalysisVerdict.DECLINED: OfferLifecycle.DECLINED,
}


class Currency(StrEnum):
    """Валюты цен, принимаемые доменом (ISO-коды)."""

    ALL = "ALL"
    AMD = "AMD"
    AZN = "AZN"
    BAM = "BAM"
    BGN = "BGN"
    BYN = "BYN"
    CHF = "CHF"
    CZK = "CZK"
    DKK = "DKK"
    EUR = "EUR"
    GBP = "GBP"
    GEL = "GEL"
    HRK = "HRK"
    HUF = "HUF"
    ISK = "ISK"
    KZT = "KZT"
    MDL = "MDL"
    MKD = "MKD"
    NOK = "NOK"
    PLN = "PLN"
    RON = "RON"
    RSD = "RSD"
    RUB = "RUB"
    SEK = "SEK"
    TRY = "TRY"
    UAH = "UAH"
    USD = "USD"


class ProcessingResult(StrEnum):
    """Исход обработки входящего сообщения (`MessageProcessingService`)."""

    ADDED = "added"
    ALREADY_PROCESSED = "already_processed"
    INVALID_MESSAGE = "invalid_message"
    MANUAL_REVIEW_REQUIRED = "manual_review_required"
    # Гард self-ingest: наша же исходящая почта не обрабатывается как входящее.
    # Значение зарезервировано за application-слоем — доменный
    # MessageProcessingService его не возвращает. В БД не хранится, поэтому
    # изменения этого перечисления миграции не требуют.
    SKIPPED_SELF = "skipped_self"


# ---------------------------------------------------------------------------
# Перечисления — Timocom vehicle
# ---------------------------------------------------------------------------


class VehicleBody(StrEnum):
    """Тип кузова из справочника TimoCom."""

    BOX = "BOX"
    CAR_TRANSPORTER = "CAR_TRANSPORTER"
    CHASSIS = "CHASSIS"
    COIL_WELL = "COIL_WELL"
    CURTAIN_SIDER = "CURTAIN_SIDER"
    DRAWER = "DRAWER"
    DUMP_TRAILER = "DUMP_TRAILER"
    EXTENDABLE_TRAILER = "EXTENDABLE_TRAILER"
    FLATBED = "FLATBED"
    INLOADER = "INLOADER"
    JUMBO = "JUMBO"
    LOW_LOADER = "LOW_LOADER"
    MEGA = "MEGA"
    MOVING_FLOOR = "MOVING_FLOOR"
    MOVING_FLOOR_FILL_MATERIAL = "MOVING_FLOOR_FILL_MATERIAL"
    PLATFORM = "PLATFORM"
    REFRIGERATOR = "REFRIGERATOR"
    SEMI_TRAILER_WITH_INCLINED_TABLE = "SEMI_TRAILER_WITH_INCLINED_TABLE"
    SILO = "SILO"
    SPECIAL_TRUCK = "SPECIAL_TRUCK"
    SWAP_BODY_TRUCK = "SWAP_BODY_TRUCK"
    TANK = "TANK"
    TAUTLINER = "TAUTLINER"
    THERMO = "THERMO"
    TIPPER_ROLL_OFF = "TIPPER_ROLL_OFF"
    TRACTOR_UNIT = "TRACTOR_UNIT"
    VAN_CAR = "VAN_CAR"


class VehicleType(StrEnum):
    """Тип транспортного средства из справочника TimoCom."""

    VEHICLE_CAR = "VEHICLE_CAR"
    VEHICLE_UP_TO_3_5_T = "VEHICLE_UP_TO_3_5_T"
    VEHICLE_UP_TO_7_5_T = "VEHICLE_UP_TO_7_5_T"
    VEHICLE_UP_TO_12_T = "VEHICLE_UP_TO_12_T"
    VEHICLE_UP_TO_18_T = "VEHICLE_UP_TO_18_T"
    TRAILER = "TRAILER"
    WAGGON_AND_DRAG = "WAGGON_AND_DRAG"


class VehicleSwapBody(StrEnum):
    """Сменный кузов или контейнер из справочника TimoCom."""

    FORTY_FEET_CONTAINER = "FORTY_FEET_CONTAINER"
    FORTY_FIVE_FEET_CONTAINER = "FORTY_FIVE_FEET_CONTAINER"
    HALFPIPE_DUMPER = "HALFPIPE_DUMPER"
    ROLL_ON_ROLL_OFF_CONTAINER = "ROLL_ON_ROLL_OFF_CONTAINER"
    SWAP_BODY = "SWAP_BODY"
    TWENTY_FEET_CONTAINER = "TWENTY_FEET_CONTAINER"


class VehicleEquipment(StrEnum):
    """Оснащение транспорта из справочника TimoCom."""

    ACCESS_RAMP = "ACCESS_RAMP"
    ADR_EQUIPMENT_SET = "ADR_EQUIPMENT_SET"
    A_PLATE = "A_PLATE"
    CUSTOMS_SEAL_STRING = "CUSTOMS_SEAL_STRING"
    ESCORT_VEHICLE_TYPE_3 = "ESCORT_VEHICLE_TYPE_3"
    ESCORT_VEHICLE_TYPE_4 = "ESCORT_VEHICLE_TYPE_4"
    FIXED_LOADING_CRANE = "FIXED_LOADING_CRANE"
    MEAT_HOOK = "MEAT_HOOK"
    PARTITION_WALL = "PARTITION_WALL"
    PORTABLE_FORKLIFT = "PORTABLE_FORKLIFT"
    PORTABLE_PUMP_TRUCK = "PORTABLE_PUMP_TRUCK"
    SATELLITE_TRACKING = "SATELLITE_TRACKING"
    SECOND_DRIVER = "SECOND_DRIVER"
    TAIL_LIFT = "TAIL_LIFT"
    TARPAULIN_COVER = "TARPAULIN_COVER"
    WOOD_STANCHIONS = "WOOD_STANCHIONS"


# ---------------------------------------------------------------------------
# Value objects — базовый идентификатор
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class UUIDIdentity:
    """Базовый UUID-идентификатор; конкретные идентификаторы наследуются от него."""

    value: UUID

    @classmethod
    def generate(cls) -> Self:
        """Создаёт идентификатор со случайным UUID."""
        return cls(value=uuid4())

    @classmethod
    def from_string(cls, value: str) -> Self:
        """Разбирает идентификатор из строкового представления UUID."""
        return cls(value=UUID(value))

    def __str__(self) -> str:
        return str(self.value)


# ---------------------------------------------------------------------------
# Value objects — идентификаторы
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MessageId(UUIDIdentity):
    """Идентификатор сообщения треда."""


@dataclass(frozen=True)
class ThreadId(UUIDIdentity):
    """Идентификатор треда переговоров."""


@dataclass(frozen=True)
class OfferId(UUIDIdentity):
    """Внутренний идентификатор оффера."""


@dataclass(frozen=True)
class NegotiationAnalysisId(UUIDIdentity):
    """Идентификатор результата LLM-анализа."""


@dataclass(frozen=True)
class TimocomId:
    """Внешний идентификатор оффера на платформе Timocom."""

    value: str

    def __post_init__(self) -> None:
        if not self.value or not self.value.strip():
            raise ValueError("TimocomId не может быть пустым")


# ---------------------------------------------------------------------------
# Value objects — участники
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Customer:
    """Компания-заказчик оффера."""

    name: str

    def __post_init__(self) -> None:
        if not self.name or not self.name.strip():
            raise ValueError("Customer.name не может быть пустым")


@dataclass(frozen=True)
class OfferContact:
    """Контактное лицо оффера: имя, фамилия и необязательный email."""

    first_name: str
    last_name: str
    email: str | None = None

    def __post_init__(self) -> None:
        if not self.first_name or not self.first_name.strip():
            raise ValueError("OfferContact.first_name не может быть пустым")
        if not self.last_name or not self.last_name.strip():
            raise ValueError("OfferContact.last_name не может быть пустым")
        if self.email is not None and not _EMAIL_RE.match(self.email):
            raise ValueError(f"OfferContact.email некорректный: {self.email}")


# ---------------------------------------------------------------------------
# Value objects — маршрут
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RoutePoint:
    """Точка маршрута: погрузка или разгрузка."""

    country: str
    city: str
    postal_code: str
    scheduled_date: date | None = None

    def __post_init__(self) -> None:
        if not self.country or not self.country.strip():
            raise ValueError("RoutePoint.country не может быть пустым")
        if not self.city or not self.city.strip():
            raise ValueError("RoutePoint.city не может быть пустым")
        if not self.postal_code or not self.postal_code.strip():
            raise ValueError("RoutePoint.postal_code не может быть пустым")


# ---------------------------------------------------------------------------
# Value objects — груз и транспорт
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CargoInfo:
    """Характеристики груза; все поля необязательны, числовые — положительные."""

    freight_description: str | None = None
    length_m: float | None = None
    weight_t: float | None = None
    distance_km: int | None = None

    def __post_init__(self) -> None:
        if self.length_m is not None and self.length_m <= 0:
            raise ValueError("CargoInfo.length_m должен быть больше нуля")
        if self.weight_t is not None and self.weight_t <= 0:
            raise ValueError("CargoInfo.weight_t должен быть больше нуля")
        if self.distance_km is not None and self.distance_km <= 0:
            raise ValueError("CargoInfo.distance_km должен быть больше нуля")


@dataclass(frozen=True)
class VehicleProperties:
    """Требования к транспорту: кузов, тип, сменный кузов, оснащение.

    Коллекции — tuple: VO неизменяем целиком, мутабельный list внутри frozen
    датакласса позволял бы менять состав мимо иммутабельности. `__post_init__`
    нормализует переданные последовательности (регидрация/ACL могут дать list).
    """

    body: tuple[VehicleBody, ...] = ()
    type: tuple[VehicleType, ...] = ()
    swap_body: tuple[VehicleSwapBody, ...] = ()
    equipment: tuple[VehicleEquipment, ...] = ()

    def __post_init__(self) -> None:
        # frozen → присваивание только через object.__setattr__.
        object.__setattr__(self, "body", tuple(self.body))
        object.__setattr__(self, "type", tuple(self.type))
        object.__setattr__(self, "swap_body", tuple(self.swap_body))
        object.__setattr__(self, "equipment", tuple(self.equipment))


# ---------------------------------------------------------------------------
# Value objects — цена
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OfferContextPrice:
    """Цена оффера: пара «сумма + валюта» либо пустое значение.

    `amount` и `currency` задаются только вместе; сумма — положительный
    конечный `Decimal`. Парсинг сырых значений (строки, запятые, float) —
    работа адаптеров на границе, не VO. Пустая цена — легальное состояние
    «цена не указана» (см. `is_empty`).
    """

    amount: Decimal | None = None
    currency: Currency | None = None

    def __post_init__(self) -> None:
        if self.amount is None and self.currency is None:
            return

        if self.amount is None:
            raise ValueError("OfferContextPrice.amount должен быть указан вместе с currency")

        if self.currency is None:
            raise ValueError("OfferContextPrice.currency должен быть указан вместе с amount")

        if not isinstance(self.amount, Decimal):
            raise TypeError("OfferContextPrice.amount должен быть Decimal")
        if not self.amount.is_finite():
            raise ValueError("OfferContextPrice.amount должен быть конечным числом")
        if self.amount <= 0:
            raise ValueError("OfferContextPrice.amount должен быть больше нуля")
        if not isinstance(self.currency, Currency):
            raise TypeError("OfferContextPrice.currency должен быть Currency")

    @property
    def is_empty(self) -> bool:
        """True, если цена не указана."""
        return self.amount is None and self.currency is None

    @property
    def is_defined(self) -> bool:
        """True, если цена указана."""
        return not self.is_empty


@dataclass(frozen=True)
class NegotiationPrice:
    """Ценовой контекст переговоров из анализа LLM."""

    original_offer_price: OfferContextPrice | None = None
    our_offered_price: OfferContextPrice | None = None
    customer_counter_price: OfferContextPrice | None = None
    price_comment: str | None = None


# ---------------------------------------------------------------------------
# Value objects — внешние ссылки на сообщения
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ExternalMessageRef:
    """Ссылка на внешнее сообщение: уникальна по паре `source` + `external_message_id`."""

    source: MessageSource
    external_message_id: str

    def __post_init__(self) -> None:
        if not self.external_message_id or not self.external_message_id.strip():
            raise ValueError("external_message_id не может быть пустым")
