"""Агрегаты домена: `OfferContext` (данные оффера) и `Thread` (переписка по нему).

Агрегаты не держат ссылок друг на друга — связь только по идентификаторам
(`OfferId` / `ThreadId`). Каждое изменение состояния сопровождается доменным
событием; application-слой забирает события через `pull_events` и публикует
наружу.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import KW_ONLY, dataclass, field
from datetime import UTC, datetime

from .entities import Message, NegotiationAnalysis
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
    DomainValidationError,
    DuplicateAnalysisError,
    DuplicateMessageError,
    MessageNotFoundError,
    OurPriceRequiredError,
    ThreadAlreadyAttachedError,
)
from .value_objects import (
    AnalysisVerdict,
    CargoInfo,
    Customer,
    ExternalMessageRef,
    MessageDirection,
    MessageId,
    NegotiationAnalysisId,
    OfferContact,
    OfferContextPrice,
    OfferId,
    OfferLifecycle,
    RoutePoint,
    ThreadId,
    TimocomId,
    VehicleProperties,
)


def _now() -> datetime:
    return datetime.now(tz=UTC)


# ---------------------------------------------------------------------------
# AggregateRoot — базовый класс агрегата
# ---------------------------------------------------------------------------


@dataclass
class AggregateRoot:
    """Базовый класс агрегата: буфер доменных событий в памяти.

    При изменении состояния агрегат записывает событие через `_record`.
    Буфер опустошается вызовом `pull_events` — в текущем коде это делают
    репозитории при `save`, складывая события в таблицу outbox той же
    транзакцией (ADR-0006).
    """

    _domain_events: list[DomainEvent] = field(
        default_factory=list, repr=False, init=False, compare=False
    )

    def _record(self, event: DomainEvent) -> None:
        self._domain_events.append(event)

    def pull_events(self) -> list[DomainEvent]:
        """Возвращает накопленные события и очищает внутренний список."""
        events = list(self._domain_events)
        self._domain_events.clear()
        return events


# ---------------------------------------------------------------------------
# OfferContext — агрегат с бизнес-данными
# ---------------------------------------------------------------------------


@dataclass
class OfferContext(AggregateRoot):
    """Бизнес-данные грузового оффера с платформы TimoCom.

    Сущность, вокруг которой ведутся переговоры: маршрут, груз, цены, контакт,
    статус. Историю коммуникации не хранит — за неё отвечает единственный
    `Thread` оффера (инвариант 1:1, см. `create_offer`), на который оффер
    ссылается только по `ThreadId`.

    Состояние переговоров разведено на две оси (ADR-0018): `_lifecycle` —
    жизненный цикл с терминальными состояниями, `_last_verdict` — проекция
    вердикта последнего LLM-анализа.

    Изменяемое состояние (`_lifecycle`, `_last_verdict`, `_on_hold`,
    `_our_price`, `_thread_id`) скрыто за read-only свойствами: менять его
    можно только командами агрегата — присваивание мимо них обошло бы
    инварианты (там, где они есть) и не записало бы доменное событие.
    Underscore-имена в конструкторе — маркер регидрации (мапперы БД), не API
    для прикладного кода.
    """

    id: OfferId
    timocom_id: TimocomId
    customer_price: OfferContextPrice
    loading: tuple[RoutePoint, ...]
    unloading: tuple[RoutePoint, ...]
    cargo: CargoInfo
    vehicle_properties: VehicleProperties
    customer: Customer
    contact: OfferContact
    _: KW_ONLY
    _our_price: OfferContextPrice = field(default_factory=OfferContextPrice)
    _lifecycle: OfferLifecycle = OfferLifecycle.ACTIVE
    _last_verdict: AnalysisVerdict | None = None
    # Дефолт совпадает с правилом рождения (ADR-0016); регидрация передаёт
    # значение из БД явно.
    _on_hold: bool = True
    creation_datetime: datetime | None = None
    _thread_id: ThreadId | None = None

    def __post_init__(self) -> None:
        # Нормализация маршрута: регидрация и тесты могут передать list —
        # храним tuple, чтобы маршрут нельзя было мутировать мимо агрегата.
        self.loading = tuple(self.loading)
        self.unloading = tuple(self.unloading)

    # ------------------------------------------------------------------
    # Read-only доступ к защищённому состоянию
    # ------------------------------------------------------------------

    @property
    def our_price(self) -> OfferContextPrice:
        """Наша цена; меняется только через `update_our_price`."""
        return self._our_price

    @property
    def lifecycle(self) -> OfferLifecycle:
        """Жизненный цикл; меняется только через `accept` / `decline` / `apply_verdict`."""
        return self._lifecycle

    @property
    def last_verdict(self) -> AnalysisVerdict | None:
        """Вердикт последнего применённого анализа; None — анализов ещё не было."""
        return self._last_verdict

    @property
    def on_hold(self) -> bool:
        """Пауза анализа; меняется только через `place_on_hold` / `release_hold`."""
        return self._on_hold

    @property
    def thread_id(self) -> ThreadId | None:
        """Тред оффера; ставится один раз через `attach_thread`."""
        return self._thread_id

    def attach_thread(self, thread_id: ThreadId) -> None:
        """Привязывает тред к офферу; повтор того же треда — no-op.

        Raises:
            ThreadAlreadyAttachedError: Если оффер уже связан с другим тредом
                (инвариант 1:1).
        """
        if self._thread_id == thread_id:
            return
        if self._thread_id is not None:
            raise ThreadAlreadyAttachedError(
                f"OfferContext {self.id.value} уже связан с тредом {self._thread_id.value}"
            )
        self._thread_id = thread_id

    def accept(self) -> None:
        """Ручной вердикт менеджера «принято»: lifecycle → ACCEPTED (ADR-0018).

        Явная команда менеджера сильнее автоматики и предыдущего ручного
        вердикта (исправление ошибочного ❌), поэтому работает из любого
        состояния. Повтор — no-op без события.
        """
        self._set_lifecycle(OfferLifecycle.ACCEPTED)

    def decline(self) -> None:
        """Ручной вердикт менеджера «отказ»: lifecycle → DECLINED; симметричен `accept`."""
        self._set_lifecycle(OfferLifecycle.DECLINED)

    def apply_verdict(self, verdict: AnalysisVerdict) -> None:
        """Применяет вердикт LLM-анализа: проекция + (для терминальных) lifecycle.

        `last_verdict` обновляется всегда — это факт «что сказал последний
        анализ», он не запрещён даже на завершённом оффере. Lifecycle вердикт
        меняет только из ACTIVE (`lifecycle_target`): опоздавший анализ не
        перезаписывает вердикт менеджера (ADR-0018). Повтор того же
        вердикта — no-op без события. Записывает `OfferLastVerdictChanged`
        и, при завершении переговоров, `OfferLifecycleChanged`.
        """
        if self._last_verdict != verdict:
            old_verdict = self._last_verdict
            self._last_verdict = verdict
            self._record(
                OfferLastVerdictChanged(
                    offer_id=self.id,
                    old_verdict=old_verdict,
                    new_verdict=verdict,
                )
            )

        target = verdict.lifecycle_target
        if target is not None and not self._lifecycle.is_terminal:
            self._set_lifecycle(target)

    def _set_lifecycle(self, new_lifecycle: OfferLifecycle) -> None:
        """Смена lifecycle с записью `OfferLifecycleChanged`; равенство — no-op."""
        if self._lifecycle == new_lifecycle:
            return

        old_lifecycle = self._lifecycle
        self._lifecycle = new_lifecycle

        self._record(
            OfferLifecycleChanged(
                offer_id=self.id,
                old_lifecycle=old_lifecycle,
                new_lifecycle=new_lifecycle,
            )
        )

    def update_our_price(self, price: OfferContextPrice) -> None:
        """Меняет нашу цену по офферу и записывает `OfferOurPriceChanged`.

        Та же цена — no-op без события. Установленную цену нельзя сменить на
        пустую: она — нижний порог торга, без него автоматические переговоры
        не имеют права идти (ADR-0016).

        Raises:
            OurPriceRequiredError: При попытке заменить установленную цену пустой.
        """
        if self._our_price == price:
            return
        if self._our_price.is_defined and price.is_empty:
            raise OurPriceRequiredError(
                f"OfferContext {self.id.value}: установленную our_price нельзя опустошить"
            )

        old_price = self._our_price
        self._our_price = price

        self._record(
            OfferOurPriceChanged(
                offer_id=self.id,
                old_price=old_price,
                new_price=price,
            )
        )

    def place_on_hold(self) -> None:
        """Ставит оффер на паузу; если уже на паузе — no-op без события.

        Записывает `OfferContextHoldChanged`. Пауза блокирует только
        автоматический запуск анализа входящих писем; смену статуса и ручные
        действия она не запрещает.
        """
        if self._on_hold:
            return
        self._on_hold = True
        self._record(OfferContextHoldChanged(offer_id=self.id, old_hold=False, new_hold=True))

    def release_hold(self) -> None:
        """Снимает оффер с паузы; если паузы нет — no-op без события.

        Снятие требует установленной `our_price`: без нижнего порога торга
        автоматические переговоры не запускаются (ADR-0016). Записывает
        `OfferContextHoldChanged`.

        Raises:
            OurPriceRequiredError: Если `our_price` не задана.
        """
        if not self._on_hold:
            return
        if self._our_price.is_empty:
            raise OurPriceRequiredError(
                f"OfferContext {self.id.value}: снятие паузы требует установленной our_price"
            )
        self._on_hold = False
        self._record(OfferContextHoldChanged(offer_id=self.id, old_hold=True, new_hold=False))

    # ------------------------------------------------------------------
    # Фабричный метод
    # ------------------------------------------------------------------

    @classmethod
    def create(
        cls,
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
    ) -> OfferContext:
        """Создаёт оффер на паузе и записывает `OfferContextCreated`.

        Новый оффер рождается с `on_hold=True`: автоматический анализ входящих
        не запускается, пока менеджер не задаст `our_price` и не снимет паузу
        через `release_hold` (ADR-0016). Это начальное состояние, а не
        изменение — `OfferContextHoldChanged` не записывается. Пауза не мешает
        исходящим письмам: welcome уходит сразу.

        Raises:
            DomainValidationError: Если нет ни одной точки погрузки или выгрузки.
        """
        if not loading:
            raise DomainValidationError("OfferContext должен содержать хотя бы одну точку погрузки")
        if not unloading:
            raise DomainValidationError("OfferContext должен содержать хотя бы одну точку выгрузки")

        offer_context = cls(
            id=offer_id,
            timocom_id=timocom_id,
            customer_price=customer_price,
            loading=tuple(loading),
            unloading=tuple(unloading),
            cargo=cargo,
            vehicle_properties=vehicle_properties,
            customer=customer,
            contact=contact,
            creation_datetime=creation_datetime,
        )
        offer_context._record(OfferContextCreated(offer_id=offer_id))
        return offer_context


# ---------------------------------------------------------------------------
# Thread — агрегат переписки
# ---------------------------------------------------------------------------


@dataclass
class Thread(AggregateRoot):
    """Переписка по офферу, не зависящая от канала-источника сообщений.

    Корень агрегата: хранит сообщения и результаты LLM-анализа. На оффер
    ссылается только по `OfferId`.
    """

    id: ThreadId
    offer_id: OfferId
    _: KW_ONLY
    # Write-once якорь матчинга входящих; ставится через `set_external_thread_id`.
    # Underscore в конструкторе — маркер регидрации (мапперы БД).
    _external_thread_id: str | None = None
    created_at: datetime = field(default_factory=_now)
    updated_at: datetime = field(default_factory=_now)

    _messages: list[Message] = field(default_factory=list, repr=False)
    _analyses: list[NegotiationAnalysis] = field(default_factory=list, repr=False)

    @property
    def external_thread_id(self) -> str | None:
        """Внешний id переписки; ставится один раз через `set_external_thread_id`."""
        return self._external_thread_id

    # ------------------------------------------------------------------
    # Фабричный метод
    # ------------------------------------------------------------------

    @classmethod
    def create(cls, thread_id: ThreadId, offer_id: OfferId) -> Thread:
        """Создаёт тред и записывает `ThreadCreated`."""
        thread = cls(id=thread_id, offer_id=offer_id)
        thread._record(ThreadCreated(thread_id=thread_id, offer_id=offer_id))
        return thread

    # ------------------------------------------------------------------
    # Команды
    # ------------------------------------------------------------------

    def add_message(self, message: Message) -> None:
        """Добавляет сообщение в тред и записывает `MessageAddedToThread`.

        Raises:
            DuplicateMessageError: Сообщение с таким id или внешней ссылкой
                уже есть в треде (дедуп держит агрегат, не только БД-индекс).
            DomainValidationError: Входящее без `external_ref` — без ссылки
                его невозможно дедуплицировать при передоставке.
        """
        if self.get_message_by_id(message.id) is not None:
            raise DuplicateMessageError(
                f"Message {message.id.value} уже есть в Thread {self.id.value}"
            )
        if message.direction == MessageDirection.INBOUND and message.external_ref is None:
            raise DomainValidationError(
                f"Thread {self.id.value}: входящее сообщение требует external_ref"
            )
        if message.external_ref is not None and self.has_external_message(message.external_ref):
            raise DuplicateMessageError(
                f"Thread {self.id.value}: сообщение с внешней ссылкой "
                f"{message.external_ref.external_message_id!r} уже есть в треде"
            )

        self._messages.append(message)
        self.updated_at = _now()
        self._record(MessageAddedToThread(thread_id=self.id, message_id=message.id))

    def add_analysis(self, analysis: NegotiationAnalysis) -> None:
        """Добавляет результат LLM-анализа и записывает `NegotiationAnalysisAdded`.

        По этому событию application-слой обновляет статус соответствующего
        `OfferContext`.

        Raises:
            MessageNotFoundError: `analysis.message_id` не указывает на
                сообщение этого треда.
            DomainValidationError: Анализ привязан не к входящему сообщению.
            DuplicateAnalysisError: Это входящее уже проанализировано
                (один анализ на сообщение).
        """
        message = self.get_message_by_id(analysis.message_id)
        if message is None:
            raise MessageNotFoundError(
                f"Message {analysis.message_id.value} не найдено в Thread {self.id.value}"
            )
        if message.direction != MessageDirection.INBOUND:
            raise DomainValidationError(
                f"Thread {self.id.value}: анализ допустим только для входящего сообщения"
            )
        if any(a.message_id == analysis.message_id for a in self._analyses):
            raise DuplicateAnalysisError(
                f"Thread {self.id.value}: сообщение {analysis.message_id.value} "
                f"уже проанализировано"
            )

        self._analyses.append(analysis)
        self.updated_at = _now()
        self._record(
            NegotiationAnalysisAdded(
                thread_id=self.id,
                analysis_id=analysis.id,
                status=analysis.status,
            )
        )

    def attach_external_ref(self, message_id: MessageId, ref: ExternalMessageRef) -> None:
        """Привязывает внешнюю ссылку к существующему сообщению треда.

        Служебная операция: например, проставить `gmail_message_id` исходящему
        письму после подтверждения отправки. Доменное событие не записывается —
        подписчикам реагировать не на что. Идемпотентна (повтор с той же
        ссылкой — no-op). Ссылка write-once: на ней держится дедуп
        (`has_external_message`), молчаливая замена ломала бы его — симметрично
        `set_external_thread_id`.

        Raises:
            MessageNotFoundError: Если сообщения с таким `message_id` в треде нет.
            DomainValidationError: У сообщения уже есть другая внешняя ссылка.
            DuplicateMessageError: Эта ссылка уже принадлежит другому сообщению треда.
        """
        message = self.get_message_by_id(message_id)
        if message is None:
            raise MessageNotFoundError(
                f"Message {message_id.value} не найдено в Thread {self.id.value}"
            )
        if message.external_ref == ref:
            return
        if message.external_ref is not None:
            raise DomainValidationError(
                f"Message {message_id.value}: external_ref уже установлен, "
                f"замена {message.external_ref.external_message_id!r} → "
                f"{ref.external_message_id!r} запрещена"
            )
        if self.has_external_message(ref):
            raise DuplicateMessageError(
                f"Thread {self.id.value}: внешняя ссылка "
                f"{ref.external_message_id!r} уже принадлежит другому сообщению"
            )
        message.external_ref = ref
        self.updated_at = _now()

    def set_external_thread_id(self, external_thread_id: str) -> None:
        """Устанавливает внешний идентификатор переписки (например, `gmail_thread_id`).

        Ставится один раз — это якорь матчинга входящих писем. Повтор того же
        значения — no-op без события. Записывает `ThreadExternalIdSet`.

        Raises:
            DomainValidationError: Если идентификатор пустой или уже установлен
                другим значением.
        """
        if not external_thread_id or not external_thread_id.strip():
            raise DomainValidationError("external_thread_id не может быть пустым")
        if self._external_thread_id == external_thread_id:
            return
        if self._external_thread_id is not None:
            raise DomainValidationError(
                f"Thread {self.id.value}: external_thread_id уже установлен, "
                f"замена {self._external_thread_id!r} → {external_thread_id!r} запрещена"
            )

        self._external_thread_id = external_thread_id
        self.updated_at = _now()
        self._record(
            ThreadExternalIdSet(
                thread_id=self.id,
                external_thread_id=external_thread_id,
            )
        )

    # ------------------------------------------------------------------
    # Запросы
    # ------------------------------------------------------------------

    @property
    def messages(self) -> list[Message]:
        """Сообщения треда в хронологическом порядке."""
        return sorted(self._messages, key=lambda m: m.created_at)

    @property
    def analyses(self) -> list[NegotiationAnalysis]:
        """Результаты анализа в хронологическом порядке."""
        return sorted(self._analyses, key=lambda a: a.created_at)

    def has_external_message(self, ref: ExternalMessageRef) -> bool:
        """Проверяет, есть ли в треде сообщение с данной внешней ссылкой."""
        return any(m.external_ref == ref for m in self._messages)

    def get_message_by_id(self, message_id: MessageId) -> Message | None:
        """Возвращает сообщение треда по идентификатору или None."""
        return next((m for m in self._messages if m.id == message_id), None)

    def last_inbound(self) -> Message | None:
        """Возвращает последнее по времени входящее сообщение треда или None."""
        for message in reversed(self.messages):
            if message.direction == MessageDirection.INBOUND:
                return message
        return None

    def last_inbound_ref(self) -> ExternalMessageRef | None:
        """Возвращает внешнюю ссылку последнего входящего сообщения, у которого она задана."""
        for message in reversed(self.messages):
            if message.direction == MessageDirection.INBOUND and message.external_ref is not None:
                return message.external_ref
        return None

    def get_analysis_by_id(self, analysis_id: NegotiationAnalysisId) -> NegotiationAnalysis | None:
        """Возвращает результат анализа по идентификатору или None."""
        return next((a for a in self._analyses if a.id == analysis_id), None)
