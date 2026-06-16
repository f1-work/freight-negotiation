"""Entrypoint процесса `api`: `python -m app.api`.

Поднимает uvicorn с FastAPI-приложением (`app.api.app:app`). `configure_logging`
вызывается в `lifespan` приложения (до первого лога), движок/сессии — там же.

Конфиг хоста/порта — через `Settings` (`API_HOST` / `API_PORT`).

Запуск::

    docker compose up -d postgres
    alembic upgrade head            # включит 0002_timocom_search_filters
    python -m app.api               # редактор на http://API_HOST:API_PORT/
"""

from __future__ import annotations

import uvicorn

from app.platform.config import get_settings


def main() -> None:
    settings = get_settings()
    uvicorn.run(
        "app.api.app:app",
        host=settings.api_host,
        port=settings.api_port,
    )


if __name__ == "__main__":
    main()
