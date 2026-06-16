"""HTTP API entrypoint (FastAPI).

Процесс `api` (`python -m app.api`): GET/PUT `/api/filters/` + раздача
HTML-редактора поискового запроса к бирже TimoCom. Фабрика — `app.api.app.create_app`.
"""

from app.api.app import app, create_app

__all__ = ["app", "create_app"]
