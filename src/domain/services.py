"""Доменные сервисы: со-создание пары «оффер + тред» и приём входящих сообщений.

Логика, не принадлежащая одному агрегату: `create_offer` координирует два
агрегата, `MessageProcessingService` инкапсулирует правила приёма входящего
сообщения в тред. I/O здесь нет — хранение абстрагировано портом
`ThreadRepository`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from .aggregates import OfferContext, Thread
from .entities import IncomingMessage, Message
from .exceptions import InvalidMessageError
from .ports import ThreadRepository
from .value_objects import (
    CargoInfo,
    Customer,
    ExternalMessageRef,
    MessageId,
    OfferContact,
    OfferContextPrice,
    OfferId,
    ProcessingResult,
    RoutePoint,
    ThreadId,
    TimocomId,
    VehicleProperties,
)

# ---------------------------------------------------------------------------
# Доменный сервис со-создания: оффер ↔ тред 1:1
# ---------------------------------------------------------------------------


def create_offer(
    *,
    offer_id: OfferId,
    timocom_id: TimocomId,
    customer_price: OfferContextPrice,
    loading: Sequence[RoutePoint],
    unloading: Sequence[RoutePoint],
    cargo: CargoInfo,
    vehicle_properties: VehicleProperties,
    customer: Customer,
    contact: OfferContact,
    creation_datetime: datetime | None = None,
    thread_id: ThreadId | None = None,
) -> tuple[OfferContext, Thread]:
    """Со-создаёт `OfferContext` и его переговорный `Thread` как пару 1:1.

    Координирует доменный сервис: ни один агрегат не создаёт другой —
    `OfferContext.create` и `Thread.create` остаются их собственными
    фабриками, связь только по `offer_id`. Оба пишут свои события
    (`OfferContextCreated`, `ThreadCreated`); вызывающая сторона сохраняет
    оба агрегата в одной транзакции — атомарность держит инвариант 1:1.

    Оффер рождается на паузе (`on_hold=True`, см. `OfferContext.create`);
    welcome-письмо треда это не блокирует (ADR-0016).
    """
    offer = OfferContext.create(
        offer_id=offer_id,
        timocom_id=timocom_id,
        customer_price=customer_price,
        loading=loading,
        unloading=unloading,
        cargo=cargo,
        vehicle_properties=vehicle_properties,
        customer=customer,
        contact=contact,
        creation_datetime=creation_datetime,
    )
    thread = Thread.create(
        thread_id=thread_id if thread_id is not None else ThreadId.generate(),
        offer_id=offer.id,
    )
    offer.attach_thread(thread.id)
    return offer, thread


# ---------------------------------------------------------------------------
# Доменный сервис приёма входящих: сообщение → существующий тред
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProcessingOutcome:
    """Результат `MessageProcessingService.process`; не доменное событие.

    `thread_id` и `message_id` заполнены настолько, насколько обработка
    продвинулась: у добавленного сообщения есть оба, у отклонённого — ни
    одного.
    """

    result: ProcessingResult
    thread_id: ThreadId | None = None
    message_id: MessageId | None = None


class MessageProcessingService:
    """Доменный сервис обработки входящего сообщения.

    Инкапсулирует правила поиска треда, проверки дубликатов и добавления
    `Message` в `Thread`. Не зависит от ORM, HTTP и других инфраструктурных
    деталей — хранение скрыто за портом `ThreadRepository`.
    """

    def __init__(self, thread_repo: ThreadRepository) -> None:
        self._thread_repo = thread_repo

    async def process(
        self,
        incoming: IncomingMessage,
    ) -> ProcessingOutcome:
        """Принимает входящее сообщение в существующий тред.

        Возвращает `ProcessingOutcome` с исходом: сообщение добавлено и тред
        сохранён, уже обработано (дубликат по внешней ссылке), некорректно
        или требует ручного разбора. Входящее никогда не создаёт новый
        `Thread`: нет треда с таким `external_thread_id` — ручной разбор.
        Бизнес-исходы выражены результатом, не исключениями; `save` при
        гонке двух потребителей за один дубликат всё же может поднять ошибку
        хранилища (уникальный индекс) — передоставка повторит вызов, и
        дубликат поймает проверка по внешней ссылке.
        """
        # --- Шаг 1: валидация ---
        try:
            incoming.validate()
        except InvalidMessageError:
            return ProcessingOutcome(
                result=ProcessingResult.INVALID_MESSAGE,
            )

        # --- Шаг 2: проверка дубликата ---
        if await self._is_duplicate(incoming.external_ref):
            return ProcessingOutcome(
                result=ProcessingResult.ALREADY_PROCESSED,
            )

        # --- Шаг 3: поиск Thread ---
        thread = await self._resolve_thread(incoming)

        if thread is None:
            return ProcessingOutcome(
                result=ProcessingResult.MANUAL_REVIEW_REQUIRED,
            )

        # --- Шаг 4: создание Message и добавление в Thread ---
        message = Message.from_incoming(
            message_id=MessageId.generate(),
            incoming=incoming,
        )

        thread.add_message(message)

        # --- Шаг 5: сохранение ---
        await self._thread_repo.save(thread)

        return ProcessingOutcome(
            result=ProcessingResult.ADDED,
            thread_id=thread.id,
            message_id=message.id,
        )

    # ------------------------------------------------------------------
    # Вспомогательные методы
    # ------------------------------------------------------------------

    async def _is_duplicate(self, ref: ExternalMessageRef) -> bool:
        return await self._thread_repo.exists_by_external_ref(ref)

    async def _resolve_thread(self, incoming: IncomingMessage) -> Thread | None:
        """Ищет существующий `Thread` по `external_thread_id`; не найден — None.

        Входящее сообщение никогда не создаёт новый тред.
        """
        if incoming.external_thread_id:
            return await self._thread_repo.find_by_external_thread_id(incoming.external_thread_id)

        return None
