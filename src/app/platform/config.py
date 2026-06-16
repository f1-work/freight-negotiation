from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from typing import Self

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TESTING = "testing"
    PRODUCTION = "production"


class LogFormat(StrEnum):
    CONSOLE = "console"
    JSON = "json"


class Settings(BaseSettings):
    """Настройки приложения, читаются из переменных окружения и `.env`.

    Используй `get_settings()` вместо прямого создания экземпляра — кэш
    гарантирует единый источник правды на весь процесс. Настройки контекстов
    (Redis, Telegram, Gmail, OpenAI, TimoCom) добавляются по мере их переноса.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    env: Environment = Environment.DEVELOPMENT

    log_level: str = "INFO"
    log_format: LogFormat = LogFormat.CONSOLE

    # Пустое значение по умолчанию — чтобы тайп-чекер не требовал передавать
    # его в конструктор. Реальная проверка наличия — в валидаторе ниже.
    database_url: str = Field(
        default="",
        description="DSN для основной БД приложения (асинхронный SQLAlchemy).",
    )
    test_database_url: str | None = Field(
        default=None,
        description=(
            "DSN отдельной БД для интеграционных тестов. Обязателен для "
            "запуска инфраструктурных тестов; в рантайме не используется."
        ),
    )
    db_echo: bool = Field(
        default=False,
        description=(
            "Эхо SQL в лог (отладка). По умолчанию выключено — иначе фоновые "
            "опросы БД мгновенно засоряют лог BEGIN/SELECT/ROLLBACK."
        ),
    )

    # Redis Streams — транспорт доменных событий (outbox-релэй → стрим → потребители).
    redis_url: str = Field(
        default="",
        description="DSN Redis для транспорта доменных событий (Streams).",
    )
    test_redis_url: str | None = Field(
        default=None,
        description="DSN отдельного Redis для тестов транспорта; в рантайме не используется.",
    )
    event_stream: str = Field(
        default="domain_events",
        description="Ключ Redis Stream, куда релэй публикует конверты событий.",
    )

    @model_validator(mode="after")
    def _require_runtime_fields(self) -> Self:
        if not self.database_url:
            raise ValueError(
                "DATABASE_URL должен быть задан (через переменную окружения или .env)."
            )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
