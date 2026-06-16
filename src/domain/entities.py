"""Сущности домена: входящее сообщение, сообщение треда, результат LLM-анализа.

`IncomingMessage` — нормализованный вход из внешнего адаптера, ещё не
принадлежащий треду; `Message` — сообщение внутри `Thread`;
`NegotiationAnalysis` — результат анализа входящего. Сырых объектов внешних
API здесь нет — нормализацию выполняют адаптеры на границе контекста (ACL).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .exceptions import InvalidMessageError
from .value_objects import (
    AnalysisVerdict,
    ExternalMessageRef,
    MessageDirection,
    MessageId,
    MessageSource,
    NegotiationAnalysisId,
    NegotiationPrice,
)

# ---------------------------------------------------------------------------
# IncomingMessage — входной объект из внешнего адаптера
# ---------------------------------------------------------------------------


@dataclass
class IncomingMessage:
    """Сообщение на входе в систему, всегда входящее.

    Приведено внешним адаптером к единому формату, но ещё не является частью
    `Thread` и не анализируется как самостоятельная бизнес-сущность.
    """

    source: MessageSource
    external_message_id: str
    external_thread_id: str | None
    text: str | None
    sent_at: datetime

    @property
    def external_ref(self) -> ExternalMessageRef:
        """Внешняя ссылка сообщения: пара `source` + `external_message_id`."""
        return ExternalMessageRef(
            source=self.source,
            external_message_id=self.external_message_id,
        )

    def validate(self) -> None:
        """Проверяет, что сообщение содержит достаточно данных для обработки.

        Raises:
            InvalidMessageError: Если нет `external_message_id`, `source` или текста.
        """
        errors: list[str] = []

        if not self.external_message_id or not self.external_message_id.strip():
            errors.append("отсутствует external_message_id")

        if not self.source:
            errors.append("отсутствует source")

        if not self.text or not self.text.strip():
            errors.append("отсутствует текст")

        if errors:
            raise InvalidMessageError(f"Некорректное сообщение: {'; '.join(errors)}")


# ---------------------------------------------------------------------------
# Message — сообщение, принятое системой и добавленное в Thread
# ---------------------------------------------------------------------------


@dataclass
class Message:
    """Нормализованное сообщение внутри `Thread`.

    Не содержит сырых объектов Telegram, email или других внешних API;
    всегда принадлежит конкретному треду. `text` не бывает None: сообщение
    без текста нечего анализировать и нечего зеркалить — невалидный вход
    отбрасывается раньше (`IncomingMessage.validate`).
    """

    id: MessageId
    text: str
    created_at: datetime
    direction: MessageDirection
    external_ref: ExternalMessageRef | None = None

    @classmethod
    def from_incoming(
        cls,
        message_id: MessageId,
        incoming: IncomingMessage,
    ) -> Message:
        """Создаёт входящий `Message` из `IncomingMessage`.

        Raises:
            InvalidMessageError: Если у входящего нет текста (бэкстоп:
                штатно такой вход отброшен `validate()` ещё в сервисе).
        """
        if incoming.text is None or not incoming.text.strip():
            raise InvalidMessageError("IncomingMessage без текста не может стать Message")
        return cls(
            id=message_id,
            text=incoming.text,
            created_at=incoming.sent_at,
            direction=MessageDirection.INBOUND,
            external_ref=incoming.external_ref,
        )

    @classmethod
    def create_outbound(
        cls,
        message_id: MessageId,
        text: str,
        created_at: datetime,
        external_ref: ExternalMessageRef | None = None,
    ) -> Message:
        """Создаёт исходящий `Message` напрямую, минуя `IncomingMessage`.

        `external_ref` пуст, пока отправка не подтверждена: внешний id
        (например, `gmail_message_id`) появляется после неё через
        `Thread.attach_external_ref` и хранится симметрично входящим — это
        включает дедуп через `Thread.has_external_message`.
        """
        return cls(
            id=message_id,
            text=text,
            created_at=created_at,
            direction=MessageDirection.OUTBOUND,
            external_ref=external_ref,
        )


# ---------------------------------------------------------------------------
# NegotiationAnalysis — результат LLM-анализа входящего сообщения
# ---------------------------------------------------------------------------


@dataclass
class NegotiationAnalysis:
    """Результат анализа входящего сообщения внешней LLM.

    Принадлежит конкретному `Thread` и привязан к проанализированному
    входящему через `message_id`. Применяется автоматически: вердикт
    анализа переводится в статус `OfferContext` подписчиком события.
    """

    id: NegotiationAnalysisId
    message_id: MessageId
    status: AnalysisVerdict
    clean_reply: str
    summary: str
    customer_intent: str
    price: NegotiationPrice
    requested_info: list[str]
    important_facts: list[str]
    suggested_reply: str
    confidence: float
    created_at: datetime

    def __post_init__(self) -> None:
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError(
                f"NegotiationAnalysis.confidence должен быть от 0.0 до 1.0, "
                f"получено: {self.confidence}"
            )
