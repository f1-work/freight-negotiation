"""Инфраструктурный мэппинг «домен ↔ Telegram»: ORM-модели и репозитории.

Две таблицы, не известные домену (пишут только handler'ы компонента):

* `telegram_links` (ключ thread_id) — «тред ↔ форумный топик ↔ карточка».
* `telegram_message_links` (ключ message_id) — «доменное сообщение ↔
  зеркальное сообщение в топике»; дедуп зеркалирования по `message_id`:
  `add` использует `ON CONFLICT DO NOTHING`, поэтому повтор/гонка — no-op.

Репозитории получают `AsyncSession` в конструкторе (ADR-0002 — сессию не
открывают сами) и возвращают plain-датаклассы (не detached ORM): handler
несёт значения между последовательными `session_scope`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.platform.db.base import Base
from domain.value_objects import MessageId, OfferId, ThreadId

# ---------------------------------------------------------------------------
# telegram_links — инфраструктурный мэппинг «тред ↔ топик ↔ карточка»
# ---------------------------------------------------------------------------


class TelegramLinkModel(Base):
    """Маппинг треда на форумный топик и закреплённую карточку.

    НЕ доменный агрегат — домен о ней не знает; пишет только handler
    ``ThreadCreated``. Ключ ``thread_id`` (PK) гарантирует «не более одного»
    топика на тред. ``message_thread_id`` / ``card_message_id`` — чекпоинты
    resume-ladder (NULL до прохождения соответствующего шага).
    """

    __tablename__ = "telegram_links"

    thread_id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(),
        sa.ForeignKey("threads.id", ondelete="CASCADE"),
        primary_key=True,
    )

    # Денормализованный handle оффера для рендера карточки. Целостность
    # мэппинга держится на ``thread_id``; отдельный FK на оффер не вводим,
    # чтобы не плодить каскад через границу агрегатов.
    offer_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid(), nullable=False)

    chat_id: Mapped[int] = mapped_column(sa.BigInteger(), nullable=False)

    # Чекпоинт шага 1 (создан топик). Невосстановим — Bot API не
    # перечисляет форумные топики.
    message_thread_id: Mapped[int | None] = mapped_column(
        sa.BigInteger(),
        nullable=True,
    )

    title: Mapped[str] = mapped_column(sa.Text(), nullable=False)

    # Чекпоинт шага 2 (опубликована карточка).
    card_message_id: Mapped[int | None] = mapped_column(
        sa.BigInteger(),
        nullable=True,
    )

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


@dataclass(frozen=True)
class TelegramLink:
    thread_id: ThreadId
    offer_id: OfferId
    chat_id: int
    title: str
    message_thread_id: int | None
    card_message_id: int | None


def _to_link(row: TelegramLinkModel) -> TelegramLink:
    return TelegramLink(
        thread_id=ThreadId(value=row.thread_id),
        offer_id=OfferId(value=row.offer_id),
        chat_id=row.chat_id,
        title=row.title,
        message_thread_id=row.message_thread_id,
        card_message_id=row.card_message_id,
    )


class TelegramLinkRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_thread_id(self, thread_id: ThreadId) -> TelegramLink | None:
        row = (
            await self._session.execute(
                select(TelegramLinkModel).where(TelegramLinkModel.thread_id == thread_id.value)
            )
        ).scalar_one_or_none()
        return _to_link(row) if row is not None else None

    async def get_by_message_thread_id(self, message_thread_id: int) -> TelegramLink | None:
        """Реверс топик→связь: из `message_thread_id` апдейта найти оффер/карточку."""
        row = (
            await self._session.execute(
                select(TelegramLinkModel).where(
                    TelegramLinkModel.message_thread_id == message_thread_id
                )
            )
        ).scalar_one_or_none()
        return _to_link(row) if row is not None else None

    async def upsert(
        self,
        *,
        thread_id: ThreadId,
        offer_id: OfferId,
        chat_id: int,
        title: str,
        message_thread_id: int | None,
        card_message_id: int | None,
    ) -> None:
        """Вставка/обновление связи (чекпоинт шага 1: топик создан)."""
        values = {
            "thread_id": thread_id.value,
            "offer_id": offer_id.value,
            "chat_id": chat_id,
            "title": title,
            "message_thread_id": message_thread_id,
            "card_message_id": card_message_id,
        }
        await self._session.execute(
            pg_insert(TelegramLinkModel)
            .values(**values)
            .on_conflict_do_update(
                index_elements=["thread_id"],
                set_={
                    "message_thread_id": message_thread_id,
                    "title": title,
                },
            )
        )

    async def set_card_message_id(self, thread_id: ThreadId, card_message_id: int) -> None:
        """Проставляет id карточки (чекпоинт шага 2). Строка уже создана шагом 1."""
        await self._session.execute(
            update(TelegramLinkModel)
            .where(TelegramLinkModel.thread_id == thread_id.value)
            .values(card_message_id=card_message_id)
        )

    async def set_title(self, thread_id: ThreadId, title: str) -> None:
        """Обновляет сохранённый заголовок топика (чекпоинт авто-правки по статусу)."""
        await self._session.execute(
            update(TelegramLinkModel)
            .where(TelegramLinkModel.thread_id == thread_id.value)
            .values(title=title)
        )

    async def list_all(self) -> list[TelegramLink]:
        rows = (await self._session.execute(select(TelegramLinkModel))).scalars().all()
        return [_to_link(row) for row in rows]


# ---------------------------------------------------------------------------
# telegram_message_links — мэппинг «доменное сообщение ↔ сообщение в топике»
# ---------------------------------------------------------------------------


class TelegramMessageLinkModel(Base):
    """Маппинг доменного сообщения на зеркальное сообщение в топике.

    НЕ доменный агрегат — пишет только handler ``MessageAddedToThread``.
    Ключ ``message_id`` (PK) гарантирует «не более одного» зеркала на
    доменное сообщение. Строка появляется одним insert'ом после успешной
    отправки.
    """

    __tablename__ = "telegram_message_links"

    message_id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(),
        sa.ForeignKey("messages.id", ondelete="CASCADE"),
        primary_key=True,
    )

    chat_id: Mapped[int] = mapped_column(sa.BigInteger(), nullable=False)
    message_thread_id: Mapped[int] = mapped_column(sa.BigInteger(), nullable=False)
    topic_message_id: Mapped[int] = mapped_column(sa.BigInteger(), nullable=False)

    # Бот-отправитель: customer = INBOUND, manager = OUTBOUND.
    sender_bot: Mapped[str] = mapped_column(sa.String(16), nullable=False)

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
        sa.CheckConstraint(
            "sender_bot IN ('manager', 'customer')",
            name="sender_bot_known",
        ),
    )


@dataclass(frozen=True)
class TelegramMessageLink:
    message_id: MessageId
    chat_id: int
    message_thread_id: int
    topic_message_id: int
    sender_bot: str


class TelegramMessageLinkRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_message_id(self, message_id: MessageId) -> TelegramMessageLink | None:
        row = (
            await self._session.execute(
                select(TelegramMessageLinkModel).where(
                    TelegramMessageLinkModel.message_id == message_id.value
                )
            )
        ).scalar_one_or_none()
        if row is None:
            return None
        return TelegramMessageLink(
            message_id=MessageId(value=row.message_id),
            chat_id=row.chat_id,
            message_thread_id=row.message_thread_id,
            topic_message_id=row.topic_message_id,
            sender_bot=row.sender_bot,
        )

    async def add(
        self,
        *,
        message_id: MessageId,
        chat_id: int,
        message_thread_id: int,
        topic_message_id: int,
        sender_bot: str,
    ) -> None:
        """Insert после успешной отправки; дедуп по `UNIQUE(message_id)`."""
        await self._session.execute(
            pg_insert(TelegramMessageLinkModel)
            .values(
                message_id=message_id.value,
                chat_id=chat_id,
                message_thread_id=message_thread_id,
                topic_message_id=topic_message_id,
                sender_bot=sender_bot,
            )
            .on_conflict_do_nothing(index_elements=["message_id"])
        )
