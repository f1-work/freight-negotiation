"""Синглтон-строка `timocom_search_filters`: ORM-модель + репозиторий.

Получает `AsyncSession` в конструкторе (ADR-0002 — сессию не открывает сам).
Хранит/читает поисковый запрос к бирже TimoCom как plain-`dict` в wire-формате
(ноль трансляции в домен). Единственная активная строка фиксирована `id = 1`;
запись — upsert по `id` (накопление строк невозможно, см. модель/миграцию 0002).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import JSONB, insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.platform.db.base import Base


class TimocomSearchFilterModel(Base):
    """Единственная активная строка с поисковым запросом к бирже TimoCom.

    НЕ доменный агрегат — домен про фильтры не знает (он канал-нейтрален; фильтр
    это инфра-конфиг TimoCom-источника на границе контекста, ACL). Пишут только
    HTTP-обработчики `app/api`. `filters` хранится в wire-формате TimoCom (ноль
    трансляции в доменные value object'ы).

    Жёсткий синглтон: `id` фиксирован значением 1, `CHECK (id = 1)` запрещает
    больше одной строки. Запись — upsert по `id` (`ON CONFLICT`); накопление
    профилей невозможно. Колонку под именованные профили добавить потом тривиально.
    """

    __tablename__ = "timocom_search_filters"

    id: Mapped[int] = mapped_column(
        sa.SmallInteger(),
        primary_key=True,
        autoincrement=False,
    )

    filters: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)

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

    __table_args__ = (sa.CheckConstraint("id = 1", name="id_singleton"),)


# Фиксированный ключ единственной активной строки (CHECK (id = 1) в схеме).
_SINGLETON_ID = 1


class TimocomSearchFilterRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def load_active(self) -> dict[str, Any] | None:
        """Возвращает сохранённый фильтр (wire-формат) или None, если строки нет."""
        return (
            await self._session.execute(
                select(TimocomSearchFilterModel.filters).where(
                    TimocomSearchFilterModel.id == _SINGLETON_ID
                )
            )
        ).scalar_one_or_none()

    async def upsert_active(self, filters: dict[str, Any]) -> dict[str, Any]:
        """Вставляет/заменяет активный фильтр (id=1), возвращает сохранённое."""
        await self._session.execute(
            pg_insert(TimocomSearchFilterModel)
            .values(id=_SINGLETON_ID, filters=filters)
            .on_conflict_do_update(
                index_elements=["id"],
                # `onupdate` модели срабатывает только на ORM-flush, не на core
                # ON CONFLICT — обновляем audit-таймстамп явно при замене.
                set_={"filters": filters, "updated_at": func.now()},
            )
        )
        return filters
