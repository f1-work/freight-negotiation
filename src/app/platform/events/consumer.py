"""`StreamConsumer` — потребитель Redis Stream `domain_events`.

Транспортная семантика: `XREADGROUP` → handler → `XACK` (ack-after-success). На
старте сначала добирается pending (id `0`), затем читаются новые (`>`); событие
без зарегистрированного handler'а сразу `XACK`'ается (no-op). Доставка
at-least-once — корректность держит идемпотентность handler'ов (ADR-0008).

Отказ (десериализация конверта или сам handler) логируется без `XACK`:
сообщение остаётся в PEL и повторяется — на старте и каждые
`pending_retry_interval` секунд в рантайме. После `max_deliveries` доставок
сообщение паркуется в DLQ-стрим `<stream>:dlq` (исходные поля + `group`/`error`)
и ack'ается, иначе перманентно падающее «poison»-сообщение зацикливало бы
дренаж pending и блокировало всю группу. Разбор DLQ ручной (`XRANGE` +
повторный `XADD`).

Модель — один consumer на группу со стабильным именем: восстановление pending
через `XREADGROUP ... 0` читает PEL ИМЕННО этого consumer'а, и на рестарте то же
имя перечитывает свой же незаакнованный хвост. Чужой «зависший» PEL (другой
`consumer_name`) потребовал бы `XCLAIM` — вне текущей модели. Группа должна быть
создана на хвосте стрима (`$`) до старта релэя, иначе опубликованные раньше
события группе не достанутся (`ensure_group` здесь идемпотентна и сама группу
тоже создаёт, но как fallback) — пре-создание групп описано в ADR-0008.

`wrap_domain_handlers` адаптирует typed-handler'ы (доменное событие) к
raw-уровню (payload), десериализуя payload через `outbox_row_to_event` перед
вызовом (ADR-0006).
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from typing import Any, cast

import structlog
from redis.asyncio import Redis
from redis.exceptions import ResponseError

from app.platform.events.envelope import EventEnvelope
from app.platform.events.serializers import outbox_row_to_event
from domain.events import DomainEvent

RawHandler = Callable[[dict[str, Any]], Awaitable[None]]
EventHandler = Callable[[DomainEvent], Awaitable[None]]


def wrap_domain_handlers(handlers: dict[str, EventHandler]) -> dict[str, RawHandler]:
    """Оборачивает typed-handler'ы: payload → `outbox_row_to_event` → handler."""

    def _wrap(event_type: str, fn: EventHandler) -> RawHandler:
        async def raw(payload: dict[str, Any]) -> None:
            await fn(outbox_row_to_event(event_type, payload))

        return raw

    return {etype: _wrap(etype, fn) for etype, fn in handlers.items()}


class StreamConsumer:
    def __init__(
        self,
        redis: Redis,
        *,
        stream: str,
        group: str,
        consumer_name: str,
        handlers: dict[str, RawHandler],
        batch_size: int = 10,
        block_ms: int = 2000,
        max_deliveries: int = 5,
        pending_retry_interval: float = 30.0,
    ) -> None:
        self._redis = redis
        self._stream = stream
        self._group = group
        self._consumer = consumer_name
        self._handlers = handlers
        self._batch_size = batch_size
        self._block_ms = block_ms
        self._max_deliveries = max_deliveries
        self._pending_retry_interval = pending_retry_interval
        self._dlq_stream = f"{stream}:dlq"
        self._log = structlog.get_logger(__name__)

    async def ensure_group(self) -> None:
        try:
            await self._redis.xgroup_create(self._stream, self._group, id="$", mkstream=True)
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    async def run_forever(self) -> None:
        await self.ensure_group()
        while await self._read_and_process("0") > 0:
            pass
        next_pending_retry = time.monotonic() + self._pending_retry_interval
        while True:
            await self._read_and_process(">")
            # Повтор pending в рантайме: упавший handler не ack'ает сообщение,
            # и без этого оно ждало бы рестарта процесса.
            if time.monotonic() >= next_pending_retry:
                await self._read_and_process("0")
                await self.report_health()
                next_pending_retry = time.monotonic() + self._pending_retry_interval

    async def report_health(self) -> None:
        """Пишет в лог глубину PEL своей группы и длину DLQ; здоровое состояние — тишина.

        Единственная телеметрия проекта — лог: без этой строки застрявшее
        сообщение видно только ручным `XPENDING`.
        """
        summary = await self._redis.xpending(self._stream, self._group)
        pending = int(summary["pending"])
        dlq_len = int(await self._redis.xlen(self._dlq_stream))
        if pending or dlq_len:
            self._log.info(
                "consumer.self_report",
                group=self._group,
                pending=pending,
                dlq=dlq_len,
            )

    async def run_once(self) -> int:
        await self.ensure_group()
        total = 0
        while (n := await self._read_and_process("0")) > 0:
            total += n
        total += await self._read_and_process(">")
        return total

    async def _read_and_process(self, start_id: str) -> int:
        block = None if start_id == "0" else self._block_ms
        raw = await self._redis.xreadgroup(
            self._group,
            self._consumer,
            {self._stream: start_id},
            count=self._batch_size,
            block=block,
        )
        if not raw:
            return 0
        response = cast("list[tuple[str, list[tuple[str, dict[str, str]]]]]", raw)
        processed = 0
        for _stream, entries in response:
            for message_id, fields in entries:
                processed += 1
                await self._handle(message_id, fields)
        return processed

    async def _handle(self, message_id: str, fields: dict[str, str]) -> None:
        # Десериализация конверта внутри try: битый payload — такой же poison,
        # как падающий handler, и не должен ронять процесс.
        try:
            envelope = EventEnvelope.from_stream_fields(fields)
            handler = self._handlers.get(envelope.event_type)
            if handler is None:
                await self._redis.xack(self._stream, self._group, message_id)
                return
            await handler(envelope.payload)
        except Exception as exc:
            self._log.exception(
                "consumer.handler_failed",
                event_type=fields.get("event_type"),
                event_id=fields.get("event_id"),
            )
            await self._park_if_exhausted(message_id, fields, exc)
            return
        await self._redis.xack(self._stream, self._group, message_id)

    async def _park_if_exhausted(
        self,
        message_id: str,
        fields: dict[str, str],
        exc: Exception,
    ) -> None:
        """Паркует сообщение в DLQ после `max_deliveries` доставок.

        Счётчик доставок ведёт сам Redis (PEL); до порога — ничего не делаем,
        сообщение повторится дренажем pending. Порядок «XADD в DLQ → XACK»
        сохраняет at-least-once: упади мы между ними, сообщение останется
        pending и запаркуется повторно (дубль в DLQ безвреден).
        """
        pending = await self._redis.xpending_range(
            self._stream, self._group, min=message_id, max=message_id, count=1
        )
        if not pending or int(pending[0]["times_delivered"]) < self._max_deliveries:
            return
        # Поля стрима — строки; xadd в стабах redis-py типизирован шире/инвариантно,
        # поэтому переменная объявлена dict[Any, Any] (ср. EventStreamPublisher.publish).
        dlq_fields: dict[Any, Any] = {**fields, "group": self._group, "error": repr(exc)}
        await self._redis.xadd(self._dlq_stream, dlq_fields)
        await self._redis.xack(self._stream, self._group, message_id)
        self._log.error(
            "consumer.message_parked",
            dlq_stream=self._dlq_stream,
            event_type=fields.get("event_type"),
            event_id=fields.get("event_id"),
            deliveries=int(pending[0]["times_delivered"]),
        )
