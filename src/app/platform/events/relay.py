"""Outbox-релэй: читает неотправленные события и публикует в Redis Stream.

Запускается воркером-процессом (`run_once` в цикле). Каждый вызов
обрабатывает один батч в рамках одной транзакции:

  1. `SELECT ... FOR UPDATE SKIP LOCKED` захватывает неотправленные строки.
  2. Для каждой строки: собрать envelope → `XADD` в стрим → проставить
     `sent_at`.
  3. Если публикация упала — конкретная строка остаётся неотправленной до
     следующего запуска (at-least-once; ADR-0008).

`sent_at` ставится ТОЛЬКО после успешного `XADD`: outbox — источник истины,
Redis — транспорт. Недоступен Redis → события копятся в БД, ничего не теряется.
I/O обработчиков в транзакцию релэя не попадает — он на стороне consumer'а.

Отправленные строки — лишь аудит-след; `run_forever` раз в час удаляет их по
истечении ретенции (`purge_sent`), иначе таблица растёт бесконечно. Релэй
работает в каждом воркере, чистка конкурентно-безопасна (DELETE идемпотентен).
Неотправленные строки не удаляются никогда.
"""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta
from typing import Any, cast

import sqlalchemy as sa
import structlog
from sqlalchemy import CursorResult, delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.platform.events.envelope import EventEnvelope, EventStreamPublisher
from app.platform.persistence.models import OutboxEventModel


class OutboxRelay:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        publisher: EventStreamPublisher,
        batch_size: int = 100,
    ) -> None:
        self._session_factory = session_factory
        self._publisher = publisher
        self._batch_size = batch_size
        self._log = structlog.get_logger(__name__)

    _PURGE_INTERVAL = 3600.0
    _RETENTION = timedelta(days=7)
    _REPORT_INTERVAL = 60.0

    async def run_forever(self, idle_sleep: float = 0.5) -> None:
        """Цикл релэя: батч за батчем; пустой батч — пауза `idle_sleep` секунд.

        Раз в `_REPORT_INTERVAL` пишет self-report о бэклоге, раз в
        `_PURGE_INTERVAL` удаляет отправленные строки старше `_RETENTION`
        (см. шапку модуля).
        """
        next_purge = time.monotonic() + self._PURGE_INTERVAL
        next_report = time.monotonic() + self._REPORT_INTERVAL
        while True:
            dispatched = await self.run_once()
            if dispatched == 0:
                await asyncio.sleep(idle_sleep)
            if time.monotonic() >= next_report:
                await self.report_health()
                next_report = time.monotonic() + self._REPORT_INTERVAL
            if time.monotonic() >= next_purge:
                await self.purge_sent(older_than=self._RETENTION)
                next_purge = time.monotonic() + self._PURGE_INTERVAL

    async def report_health(self) -> None:
        """Пишет в лог число неотправленных строк; здоровое состояние — тишина.

        Бэклог растёт, когда публикация в Redis не успевает или падает
        (`publish_failed` уже в логе — здесь виден масштаб). count быстрый:
        partial-индекс `ix_outbox_unsent` покрывает ровно этот предикат.
        """
        async with self._session_factory() as session:
            unsent = (
                await session.execute(
                    select(sa.func.count())
                    .select_from(OutboxEventModel)
                    .where(OutboxEventModel.sent_at.is_(None))
                )
            ).scalar_one()
        if unsent:
            self._log.info("outbox.self_report", unsent=unsent)

    async def purge_sent(self, older_than: timedelta) -> int:
        """Удаляет отправленные строки старше `older_than`; возвращает их число."""
        async with self._session_factory() as session:
            # DML возвращает CursorResult (с rowcount), но execute типизирован
            # базовым Result — сужаем явно.
            result = cast(
                "CursorResult[Any]",
                await session.execute(
                    delete(OutboxEventModel).where(
                        OutboxEventModel.sent_at.is_not(None),
                        OutboxEventModel.sent_at < sa.func.now() - older_than,
                    )
                ),
            )
            await session.commit()
        deleted = result.rowcount or 0
        if deleted:
            self._log.info("outbox.purged", deleted=deleted, retention=str(older_than))
        return deleted

    async def run_once(self) -> int:
        """Обрабатывает один батч. Возвращает число успешно отправленных строк."""
        async with self._session_factory() as session:
            rows = await self._claim_batch(session)
            if not rows:
                await session.rollback()
                return 0

            dispatched = 0
            for row in rows:
                if await self._dispatch_row(session, row):
                    dispatched += 1

            await session.commit()
            self._log.info(
                "outbox.batch_done",
                fetched=len(rows),
                dispatched=dispatched,
            )
            return dispatched

    async def _claim_batch(
        self,
        session: AsyncSession,
    ) -> list[OutboxEventModel]:
        stmt = (
            select(OutboxEventModel)
            .where(OutboxEventModel.sent_at.is_(None))
            .order_by(OutboxEventModel.created_at)
            .limit(self._batch_size)
            .with_for_update(skip_locked=True)
        )
        result = await session.execute(stmt)
        return list(result.scalars().all())

    async def _dispatch_row(
        self,
        session: AsyncSession,
        row: OutboxEventModel,
    ) -> bool:
        envelope = EventEnvelope(
            event_id=str(row.id),
            event_type=row.event_type,
            payload=row.payload,
            occurred_at=str(row.payload.get("occurred_at", "")),
        )

        try:
            await self._publisher.publish(envelope)
        except Exception:
            self._log.exception(
                "outbox.publish_failed",
                outbox_id=str(row.id),
                event_type=row.event_type,
            )
            return False

        await session.execute(
            update(OutboxEventModel)
            .where(OutboxEventModel.id == row.id)
            .values(sent_at=sa.func.now())
        )
        return True
