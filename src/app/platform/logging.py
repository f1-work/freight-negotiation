from __future__ import annotations

import logging
import sys

import structlog
from structlog.types import Processor

from app.platform.config import LogFormat, Settings


def configure_logging(settings: Settings) -> None:
    """Настраивает structlog и мост со стандартным logging.

    Вызывать один раз при старте процесса (точки входа api/bot/worker).
    """
    log_level = logging.getLevelNamesMapping().get(
        settings.log_level.upper(),
        logging.INFO,
    )

    shared_processors: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]

    renderer: Processor
    if settings.log_format is LogFormat.JSON:
        renderer = structlog.processors.JSONRenderer()
    else:
        renderer = structlog.dev.ConsoleRenderer(colors=True)

    structlog.configure(
        processors=[*shared_processors, renderer],
        wrapper_class=structlog.make_filtering_bound_logger(log_level),
        context_class=dict,
        # stdlib LoggerFactory согласован с ``logging.basicConfig`` ниже.
        # PrintLoggerFactory тоже работает, но его логгер не выставляет
        # атрибут ``.name``, который требуется процессору ``add_logger_name``.
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    # Прокидываем логи стандартного logging (SQLAlchemy, uvicorn, aiogram)
    # через ту же воронку — чтобы вывод сторонних библиотек был
    # форматирован единообразно.
    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=log_level,
    )
