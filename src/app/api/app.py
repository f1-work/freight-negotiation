"""Фабрика FastAPI-приложения фильтров TimoCom.

Первое реальное включение процесса `api`: поднимает GET/PUT `/api/filters/` и
раздаёт HTML-редактор из той же точки (same-origin → CORS не нужен).

`create_app` принимает необязательную `session_factory`:
- прод (`__main__`): не передаётся → ресурсы создаёт `lifespan` (свой engine,
  `configure_logging` до первого лога, `dispose` на остановке);
- тесты: передаётся фабрика над тестовой БД → кладётся в `app.state` сразу, без
  lifespan (ASGI-транспорт его не запускает).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.routes import router
from app.platform.config import get_settings
from app.platform.db.engine import create_engine, create_session_factory
from app.platform.logging import configure_logging

_STATIC_DIR = Path(__file__).resolve().parent / "static"
_EDITOR_HTML = _STATIC_DIR / "index.html"


def create_app(
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        settings = get_settings()
        configure_logging(settings)
        owns_engine = getattr(app.state, "session_factory", None) is None
        if owns_engine:
            engine = create_engine(settings)
            app.state.session_factory = create_session_factory(engine)
        try:
            yield
        finally:
            if owns_engine:
                await engine.dispose()

    app = FastAPI(title="TimoCom search filters", lifespan=lifespan)

    # Тестам (ASGI-транспорт не запускает lifespan) фабрику кладём сразу.
    if session_factory is not None:
        app.state.session_factory = session_factory

    app.include_router(router)

    @app.get("/", include_in_schema=False)
    async def editor() -> FileResponse:
        """Раздаёт HTML-редактор фильтра (same-origin с API)."""
        return FileResponse(_EDITOR_HTML)

    return app


app = create_app()
