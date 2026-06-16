"""Gateway-хранилище сырых входящих писем (для replay/аудита): модель + store.

НЕ доменная сущность: домен хранит только cleaned-текст в `Message.text`. Здесь
лежат raw + cleaned, ключ `external_message_id` (= gmail_message_id). Запись
идемпотентна (`ON CONFLICT DO NOTHING`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import JSONB, insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.platform.db.base import Base


class GmailInboundRawModel(Base):
    """Сырое входящее письмо Gmail (raw + cleaned).

    НЕ доменный агрегат — домен хранит только cleaned-текст в `Message.text`. Эта
    таблица принадлежит email-шлюзу и нужна для replay/аудита: regex-чистка тел
    необратима. Ключ `external_message_id` (= gmail_message_id) совпадает с
    `ExternalMessageRef.external_message_id` входящего сообщения.
    """

    __tablename__ = "gmail_inbound_raw"

    external_message_id: Mapped[str] = mapped_column(sa.String(512), primary_key=True)

    gmail_thread_id: Mapped[str] = mapped_column(sa.String(255), nullable=False)

    raw_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    cleaned_text: Mapped[str] = mapped_column(sa.Text(), nullable=False)

    # RFC 5322 заголовок Message-ID входящего письма (НЕ gmail API id). Нужен для
    # корректной склейки цепочки у получателя (In-Reply-To/References) — клиенты
    # вроде Яндекс.Почты тредят по нему, а не по gmail threadId. Nullable: у писем
    # без заголовка его может не быть.
    message_id_header: Mapped[str | None] = mapped_column(sa.String(512), nullable=True)

    # Бизнес-таймстамп: когда письмо было выбрано из ящика.
    fetched_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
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

    __table_args__ = (sa.Index("ix_gmail_inbound_raw_gmail_thread_id", "gmail_thread_id"),)


class GmailRawStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def save(
        self,
        *,
        external_message_id: str,
        gmail_thread_id: str,
        raw_payload: dict[str, Any],
        cleaned_text: str,
        message_id_header: str | None = None,
    ) -> None:
        await self._session.execute(
            pg_insert(GmailInboundRawModel)
            .values(
                external_message_id=external_message_id,
                gmail_thread_id=gmail_thread_id,
                raw_payload=raw_payload,
                cleaned_text=cleaned_text,
                message_id_header=message_id_header,
            )
            .on_conflict_do_nothing(index_elements=["external_message_id"])
        )

    async def get_message_id_header(self, external_message_id: str) -> str | None:
        """RFC Message-ID входящего письма по его gmail_message_id (для In-Reply-To)."""
        result = await self._session.execute(
            select(GmailInboundRawModel.message_id_header).where(
                GmailInboundRawModel.external_message_id == external_message_id
            )
        )
        return result.scalar_one_or_none()
