"""SQLAlchemy ORM-модели — представление домена в БД.

Эти классы — НЕ доменные объекты. Мапперы из
``app/platform/persistence/mappers.py`` переводят между доменными агрегатами /
сущностями / value object'ами и этими строками. Такое разделение оставляет
домен свободным от ORM-вопросов, а схему — от доменных инвариантов.

Каждая таблица несёт row-level audit-колонки ``created_at`` / ``updated_at``
(ADR-0003). Там, где домен уже даёт бизнес-таймстампы (например,
``Thread.created_at``, ``Message.created_at``), они закрывают требование
напрямую. В остальных случаях колонки управляются БД через ``server_default``
и ``onupdate``.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import Enum
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.platform.db.base import Base
from domain.value_objects import (
    AnalysisVerdict,
    MessageDirection,
    MessageSource,
    OfferLifecycle,
)

# ---------------------------------------------------------------------------
# Переиспользуемые фабрики колонок
# ---------------------------------------------------------------------------


def _enum_column(python_enum: type[Enum], name: str) -> sa.Enum:
    """Строит PostgreSQL ENUM-колонку из Python-овского ``StrEnum`` (ADR-0005).

    ``values_callable`` заставляет SQLAlchemy сохранять ``enum.value``
    (строку в нижнем регистре), а не ``enum.name`` (идентификатор
    в верхнем регистре).
    """
    return sa.Enum(
        python_enum,
        name=name,
        values_callable=lambda obj: [member.value for member in obj],
        native_enum=True,
        validate_strings=True,
    )


# Единственный экземпляр PG-типа `analysis_verdict` на оба использования
# (offer_contexts.last_verdict и negotiation_analyses.status): два отдельных
# sa.Enum с одним именем дублировали бы CREATE TYPE в create-from-metadata.
_ANALYSIS_VERDICT_ENUM = _enum_column(AnalysisVerdict, "analysis_verdict")


# ---------------------------------------------------------------------------
# offer_contexts
# ---------------------------------------------------------------------------


class OfferContextModel(Base):
    """Строка-представление агрегата ``OfferContext``.

    История переписки (``Thread`` / ``Message`` / ``NegotiationAnalysis``)
    здесь СОЗНАТЕЛЬНО не хранится — агрегат ссылается на треды только по
    id, а обратное направление восстанавливается через ``threads.offer_id``.
    """

    __tablename__ = "offer_contexts"

    id: Mapped[uuid.UUID] = mapped_column(sa.Uuid(), primary_key=True)

    timocom_id: Mapped[str] = mapped_column(
        sa.String(255),
        nullable=False,
        unique=True,
    )

    # Value object ``OfferContextPrice``. NULL когда цена пустая (ADR-0004).
    # Схема JSON-документа: {"amount": "<decimal-as-string>",
    # "currency": "<ISO-код>"}.
    customer_price: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
    )
    our_price: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
    )

    # Маршрут. Должен содержать минимум одну точку с каждой стороны —
    # это проверяет доменная фабрика, не схема.
    loading: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    unloading: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)

    # Value object'ы ``CargoInfo`` / ``VehicleProperties``. Присутствуют
    # всегда, даже когда все внутренние поля пустые — у датаклассов есть
    # дефолты.
    cargo: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    vehicle_properties: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
    )

    # Value object'ы ``Customer`` / ``OfferContact``, развёрнутые в колонки.
    # Они маленькие, обязательные, по ним возможны фильтры — JSONB здесь
    # только лишил бы индексируемости.
    customer_name: Mapped[str] = mapped_column(sa.String(255), nullable=False)
    contact_first_name: Mapped[str] = mapped_column(sa.String(255), nullable=False)
    contact_last_name: Mapped[str] = mapped_column(sa.String(255), nullable=False)
    contact_email: Mapped[str | None] = mapped_column(sa.String(255), nullable=True)

    # Две оси состояния переговоров (ADR-0018). Lifecycle — маленькая state
    # machine с терминальными состояниями; server_default согласован с
    # правилом рождения домена (ACTIVE): INSERT мимо маппера не родит
    # завершённый оффер.
    lifecycle: Mapped[OfferLifecycle] = mapped_column(
        _enum_column(OfferLifecycle, "offer_lifecycle"),
        nullable=False,
        server_default=OfferLifecycle.ACTIVE.value,
    )

    # Проекция вердикта последнего LLM-анализа; NULL — анализов ещё не было.
    # Переиспользует PG-тип analysis_verdict колонки negotiation_analyses.status.
    last_verdict: Mapped[AnalysisVerdict | None] = mapped_column(
        _ANALYSIS_VERDICT_ENUM,
        nullable=True,
    )

    # Скалярный флаг паузы оффера: по нему возможен фильтр «офферы на паузе»
    # → колонка (не JSONB). server_default согласован с правилом рождения
    # домена (ADR-0016): INSERT мимо маппера не родит оффер без паузы.
    on_hold: Mapped[bool] = mapped_column(
        sa.Boolean(),
        nullable=False,
        server_default=sa.true(),
    )

    # Бизнес-таймстамп из самого оффера Timocom ("когда оффер был создан в
    # Timocom"). Это НЕ те же самые колонки, что row-level audit ниже.
    creation_datetime: Mapped[datetime | None] = mapped_column(
        sa.DateTime(timezone=True),
        nullable=True,
    )

    # Row-level audit-таймстампы (ADR-0003).
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
        onupdate=sa.func.now(),
    )

    __table_args__ = (
        sa.Index("ix_offer_contexts_lifecycle", "lifecycle"),
        sa.Index("ix_offer_contexts_last_verdict", "last_verdict"),
        sa.Index("ix_offer_contexts_creation_datetime", "creation_datetime"),
    )


# ---------------------------------------------------------------------------
# threads
# ---------------------------------------------------------------------------


class ThreadModel(Base):
    """Строка-представление агрегата ``Thread``.

    ``created_at`` / ``updated_at`` — это бизнес-таймстампы из домена
    (управляются самим ``Thread``, не БД). Они же закрывают требование
    ADR-0003 к row-level audit — один набор колонок на обе роли.
    """

    __tablename__ = "threads"

    id: Mapped[uuid.UUID] = mapped_column(sa.Uuid(), primary_key=True)

    offer_id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(),
        sa.ForeignKey("offer_contexts.id", ondelete="RESTRICT"),
        nullable=False,
    )

    # gmail_thread_id — основной механизм для матчинга входящих писем.
    # NULL до момента, пока не отправлено первое исходящее.
    external_thread_id: Mapped[str | None] = mapped_column(
        sa.String(255),
        nullable=True,
        unique=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        nullable=False,
    )

    # Уникальность закрепляет инвариант «один тред на оффер» (1:1) в БД.
    __table_args__ = (sa.Index("ix_threads_offer_id", "offer_id", unique=True),)


# ---------------------------------------------------------------------------
# messages
# ---------------------------------------------------------------------------


class MessageModel(Base):
    """Строка-представление сущности ``Message`` внутри Thread.

    Сообщения практически append-only; ``updated_at`` существует только
    чтобы удовлетворить требование ADR-0003 и в норме совпадает с
    ``created_at``.
    """

    __tablename__ = "messages"

    id: Mapped[uuid.UUID] = mapped_column(sa.Uuid(), primary_key=True)

    thread_id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(),
        sa.ForeignKey("threads.id", ondelete="CASCADE"),
        nullable=False,
    )

    text: Mapped[str | None] = mapped_column(sa.Text(), nullable=True)

    direction: Mapped[MessageDirection] = mapped_column(
        _enum_column(MessageDirection, "message_direction"),
        nullable=False,
    )

    # Бизнес-таймстамп (когда доменная сущность ``Message`` была создана).
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        nullable=False,
    )

    # Компоненты ``ExternalMessageRef``. Оба NULL для исходящих сообщений;
    # оба NOT NULL для входящих — это гарантируется check-констрейнтом ниже.
    external_source: Mapped[MessageSource | None] = mapped_column(
        _enum_column(MessageSource, "message_source"),
        nullable=True,
    )
    external_message_id: Mapped[str | None] = mapped_column(
        sa.String(512),
        nullable=True,
    )

    # Row-level audit-таймстамп (ADR-0003).
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
        onupdate=sa.func.now(),
    )

    __table_args__ = (
        sa.CheckConstraint(
            "(external_source IS NULL AND external_message_id IS NULL) "
            "OR (external_source IS NOT NULL "
            "AND external_message_id IS NOT NULL)",
            name="external_ref_pair_consistency",
        ),
        # Дедуп входящих сообщений. Partial unique — применяется только к
        # входящим строкам, где обе колонки NOT NULL.
        sa.Index(
            "uq_messages_external_ref",
            "external_source",
            "external_message_id",
            unique=True,
            postgresql_where=sa.text(
                "external_source IS NOT NULL AND external_message_id IS NOT NULL"
            ),
        ),
        sa.Index(
            "ix_messages_thread_id_created_at",
            "thread_id",
            "created_at",
        ),
    )


# ---------------------------------------------------------------------------
# negotiation_analyses
# ---------------------------------------------------------------------------


class NegotiationAnalysisModel(Base):
    """Строка-представление сущности ``NegotiationAnalysis``.

    Append-only на практике; ``updated_at`` существует только чтобы
    удовлетворить требование ADR-0003.
    """

    __tablename__ = "negotiation_analyses"

    id: Mapped[uuid.UUID] = mapped_column(sa.Uuid(), primary_key=True)

    thread_id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(),
        sa.ForeignKey("threads.id", ondelete="CASCADE"),
        nullable=False,
    )
    message_id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(),
        sa.ForeignKey("messages.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )

    status: Mapped[AnalysisVerdict] = mapped_column(
        _ANALYSIS_VERDICT_ENUM,
        nullable=False,
    )

    clean_reply: Mapped[str] = mapped_column(sa.Text(), nullable=False)
    summary: Mapped[str] = mapped_column(sa.Text(), nullable=False)
    customer_intent: Mapped[str] = mapped_column(sa.Text(), nullable=False)

    # Value object ``NegotiationPrice``. Присутствует всегда, даже когда
    # все внутренние поля None (у датакласса есть дефолты).
    price: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)

    requested_info: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    important_facts: Mapped[list[str]] = mapped_column(JSONB, nullable=False)

    suggested_reply: Mapped[str] = mapped_column(sa.Text(), nullable=False)
    confidence: Mapped[float] = mapped_column(sa.Float(), nullable=False)

    # Бизнес-таймстамп (когда доменный ``NegotiationAnalysis`` был создан).
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        nullable=False,
    )

    # Row-level audit-таймстамп (ADR-0003).
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
        onupdate=sa.func.now(),
    )

    __table_args__ = (
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name="confidence_range",
        ),
        sa.Index(
            "ix_negotiation_analyses_thread_id_created_at",
            "thread_id",
            "created_at",
        ),
    )


# ---------------------------------------------------------------------------
# outbox
# ---------------------------------------------------------------------------


class OutboxEventModel(Base):
    """Строка outbox для транзакционной публикации доменных событий (ADR-0006).

    Репозитории сохраняют агрегат и в той же транзакции добавляют сюда его
    ``pull_events()``. Outbox-релэй читает неотправленные строки и
    публикует их в шину событий приложения.
    """

    __tablename__ = "outbox"

    id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(),
        primary_key=True,
        default=uuid.uuid4,
    )
    event_type: Mapped[str] = mapped_column(sa.String(128), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    )
    sent_at: Mapped[datetime | None] = mapped_column(
        sa.DateTime(timezone=True),
        nullable=True,
    )

    # Row-level audit-таймстамп (ADR-0003). Для строк outbox отслеживает
    # единственное изменение, которое с ними происходит — выставление
    # ``sent_at`` из NULL в таймстамп со стороны релэя.
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
        onupdate=sa.func.now(),
    )

    __table_args__ = (
        # Релэй выбирает неотправленные строки в порядке создания.
        # Partial-индекс только по неотправленной части держит этот запрос
        # быстрым, как бы outbox ни рос: PostgreSQL пропускает уже
        # отправленные строки целиком.
        sa.Index(
            "ix_outbox_unsent",
            "created_at",
            postgresql_where=sa.text("sent_at IS NULL"),
        ),
    )
