"""SQLAlchemy-реализация доменного порта ``ThreadRepository``.

Загружает агрегат целиком (Thread + Messages + NegotiationAnalyses) при
чтении, делает upsert при сохранении и добавляет ``pull_events()`` в
outbox в той же транзакции (ADR-0006).
"""

from __future__ import annotations

from sqlalchemy import and_, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.platform.events.serializers import event_to_outbox_row
from app.platform.persistence.mappers import (
    message_from_row,
    message_to_row,
    negotiation_analysis_from_row,
    negotiation_analysis_to_row,
    thread_from_row,
    thread_to_row,
)
from app.platform.persistence.models import (
    MessageModel,
    NegotiationAnalysisModel,
    OutboxEventModel,
    ThreadModel,
)
from domain.aggregates import Thread
from domain.ports import ThreadRepository
from domain.value_objects import ExternalMessageRef, ThreadId


class SqlAlchemyThreadRepository(ThreadRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def exists_by_external_ref(self, ref: ExternalMessageRef) -> bool:
        result = await self._session.execute(
            select(MessageModel.id)
            .where(
                and_(
                    MessageModel.external_source == ref.source,
                    MessageModel.external_message_id == ref.external_message_id,
                )
            )
            .limit(1)
        )
        return result.scalar_one_or_none() is not None

    async def find_by_external_thread_id(
        self,
        external_thread_id: str,
    ) -> Thread | None:
        result = await self._session.execute(
            select(ThreadModel.id).where(ThreadModel.external_thread_id == external_thread_id)
        )
        thread_uuid = result.scalar_one_or_none()
        if thread_uuid is None:
            return None
        return await self._load(ThreadId(value=thread_uuid))

    async def get(self, thread_id: ThreadId) -> Thread | None:
        exists = await self._session.execute(
            select(ThreadModel.id).where(ThreadModel.id == thread_id.value)
        )
        if exists.scalar_one_or_none() is None:
            return None
        return await self._load(thread_id)

    async def save(self, thread: Thread) -> None:
        """UPSERT Thread, INSERT-or-update-ref для сообщений, INSERT-or-skip анализов.

        Текст/направление сообщений append-only. Исключение —
        ``external_ref``: проставляется ПОСЛЕ записи сообщения (привязка
        исходящего письма к доменному сообщению), поэтому при конфликте
        обновляем только внешние колонки через ``COALESCE(existing, excluded)``
        — write-once, как у `Thread.attach_external_ref`: уже установленную
        ссылку не перепишет ни NULL, ни другое значение. Так же защищён
        ``external_thread_id`` треда — якорь матчинга входящих: устаревший
        агрегат (загруженный до установки id) не должен обнулить его при
        сохранении. Это сохраняет идемпотентность повторного сохранения
        агрегата.
        """
        thread_data = thread_to_row(thread)
        # ``created_at`` / ``updated_at`` приходят из домена — явное
        # переопределение ``now()`` здесь не нужно (Thread сам выставляет
        # ``updated_at`` при изменениях).
        thread_stmt = pg_insert(ThreadModel).values(**thread_data)
        thread_update = {
            k: v for k, v in thread_data.items() if k not in ("id", "external_thread_id")
        }
        # external_thread_id write-once: уже сохранённое значение не
        # перетираем NULL'ом из устаревшего чтения (симметрично external_ref).
        thread_update["external_thread_id"] = func.coalesce(
            ThreadModel.external_thread_id,
            thread_stmt.excluded.external_thread_id,
        )

        await self._session.execute(
            thread_stmt.on_conflict_do_update(
                index_elements=["id"],
                set_=thread_update,
            )
        )

        for message in thread.messages:
            msg_data = message_to_row(thread.id, message)
            stmt = pg_insert(MessageModel).values(**msg_data)
            await self._session.execute(
                stmt.on_conflict_do_update(
                    index_elements=["id"],
                    set_={
                        "external_source": func.coalesce(
                            MessageModel.external_source, stmt.excluded.external_source
                        ),
                        "external_message_id": func.coalesce(
                            MessageModel.external_message_id,
                            stmt.excluded.external_message_id,
                        ),
                    },
                )
            )

        for analysis in thread.analyses:
            analysis_data = negotiation_analysis_to_row(thread.id, analysis)
            await self._session.execute(
                pg_insert(NegotiationAnalysisModel)
                .values(**analysis_data)
                .on_conflict_do_nothing(index_elements=["id"])
            )

        events = thread.pull_events()
        for event in events:
            event_type, payload = event_to_outbox_row(event)
            self._session.add(OutboxEventModel(event_type=event_type, payload=payload))

    async def _load(self, thread_id: ThreadId) -> Thread:
        thread_row = (
            await self._session.execute(
                select(ThreadModel).where(ThreadModel.id == thread_id.value)
            )
        ).scalar_one()

        message_rows = (
            (
                await self._session.execute(
                    select(MessageModel)
                    .where(MessageModel.thread_id == thread_id.value)
                    .order_by(MessageModel.created_at)
                )
            )
            .scalars()
            .all()
        )

        analysis_rows = (
            (
                await self._session.execute(
                    select(NegotiationAnalysisModel)
                    .where(NegotiationAnalysisModel.thread_id == thread_id.value)
                    .order_by(NegotiationAnalysisModel.created_at)
                )
            )
            .scalars()
            .all()
        )

        return thread_from_row(
            thread_row,
            [message_from_row(row) for row in message_rows],
            [negotiation_analysis_from_row(row) for row in analysis_rows],
        )
