"""Регистрация ВСЕХ ORM-моделей проекта в Base.metadata.

Единственное место, где platform импортирует модели, — исключительно ради
metadata (alembic autogenerate и create-from-metadata в тестах). Модули
моделей обязаны быть лёгкими на импорт (sa + Base + domain VO). Модели
контекстов (email / telegram / timocom) регистрируются здесь по мере их
переноса.
"""

from app.email import raw_store  # noqa: F401
from app.platform.db.base import Base
from app.platform.persistence import models  # noqa: F401
from app.telegram import links  # noqa: F401
from app.timocom import filters  # noqa: F401

metadata = Base.metadata
