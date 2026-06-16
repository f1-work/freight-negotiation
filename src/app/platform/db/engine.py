from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.platform.config import Settings


def create_engine(settings: Settings) -> AsyncEngine:
    """Создаёт асинхронный SQLAlchemy-движок для заданной БД.

    `echo` управляется явным флагом `DB_ECHO` (по умолчанию выключен): фоновые
    опросы БД иначе мгновенно засоряют лог. Включать только для точечной
    отладки.
    """
    return create_async_engine(
        settings.database_url,
        echo=settings.db_echo,
        future=True,
        pool_pre_ping=True,
    )


def create_session_factory(
    engine: AsyncEngine,
) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=engine,
        expire_on_commit=False,
        class_=AsyncSession,
    )


@asynccontextmanager
async def session_scope(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """Отдаёт `AsyncSession` с правилом commit-on-success / rollback-on-error.

    Использовать в коде адаптеров и use case'ов, которые владеют unit of
    work. Репозитории сами сессию не открывают — получают её снаружи (ADR-0002).
    """
    session = session_factory()
    try:
        yield session
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()
