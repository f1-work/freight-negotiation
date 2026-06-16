"""HTTP-роуты фильтров TimoCom: `GET`/`PUT /api/filters/`.

Обработчики тонкие: валидация на границе — Pydantic-схемой (`schemas.py`), доступ
к данным — через `TimocomSearchFilterRepository`. Сессию выдаёт зависимость
`get_session` (берёт фабрику из `app.state`; commit-on-success через
`session_scope`).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import DEFAULT_FILTERS, TimocomSearchFilter
from app.platform.db.engine import session_scope
from app.timocom.filters import TimocomSearchFilterRepository

router = APIRouter(prefix="/api/filters")


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Отдаёт `AsyncSession` из фабрики в `app.state` (commit/rollback внутри)."""
    session_factory = request.app.state.session_factory
    async with session_scope(session_factory) as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


@router.get("/")
async def get_filters(session: SessionDep) -> dict[str, Any]:
    """Вернуть активный фильтр в обёртке `{"filters": ...}`.

    На пустом хранилище отдаём `DEFAULT_FILTERS` (200, не 404) — редактор
    показывает рабочий дефолт «Loaded from backend», а не ложный «offline».
    """
    repo = TimocomSearchFilterRepository(session)
    stored = await repo.load_active()
    return {"filters": stored if stored is not None else DEFAULT_FILTERS}


@router.put("/")
async def put_filters(
    payload: TimocomSearchFilter,
    session: SessionDep,
) -> dict[str, Any]:
    """Сохранить/заменить активный фильтр.

    Принимает голый объект (как шлёт редактор); FastAPI валидирует его схемой
    `TimocomSearchFilter` (невалидное → 422 до входа сюда, в БД ничего не
    пишется). Возвращает сохранённый объект в wire-формате.
    """
    repo = TimocomSearchFilterRepository(session)
    return await repo.upsert_active(payload.model_dump(mode="json"))
