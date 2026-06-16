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

    # --- TimoCom-источник офферов (worker `timocom`): опрос биржи + ACL-маппинг ---
    timocom_api_base_url: str = Field(
        default="https://sandbox.timocom.com/freight-exchange/3",
        description="База TimoCom Freight-Exchange API; песочница↔прод — сменой этого URL.",
    )
    timocom_username: str = Field(default="", description="Логин Basic-auth TimoCom API.")
    timocom_password: str = Field(default="", description="Пароль Basic-auth TimoCom API.")
    timocom_poll_interval: float = Field(
        default=60.0,
        description="Период (сек) опроса биржи в poll-loop воркера timocom.",
    )
    timocom_max_results: int = Field(
        default=30,
        description="maxResults одного запроса search (v1 без листания).",
    )
    timocom_relay_batch_size: int = Field(
        default=10,
        description="Размер батча outbox-релэя воркера timocom.",
    )
    timocom_contact_email_override: str | None = Field(
        default=None,
        description=(
            "Если задан — контакт всех ингестнутых офферов перекрывается этим адресом "
            "(тест-safety: иначе welcome ушёл бы на фейковые sandbox-адреса). Не задан → "
            "реальный контактный email оффера."
        ),
    )

    # --- HTTP API (worker `api`): редактор поискового фильтра TimoCom ---
    api_host: str = Field(default="0.0.0.0", description="Хост uvicorn для процесса api.")  # noqa: S104
    api_port: int = Field(default=8000, description="Порт uvicorn для процесса api.")

    @model_validator(mode="after")
    def _require_runtime_fields(self) -> Self:
        if not self.database_url:
            raise ValueError(
                "DATABASE_URL должен быть задан (через переменную окружения или .env)."
            )
        return self

    def require_timocom(self) -> None:
        """Проверяет конфигурацию TimoCom-воркера на старте процесса.

        Не глобальный валидатор: инфраструктурным тестам нужен только PostgreSQL,
        и они не должны падать из-за отсутствия Redis/учётных данных биржи.
        """
        missing = [
            name
            for name, value in (
                ("REDIS_URL", self.redis_url),
                ("TIMOCOM_USERNAME", self.timocom_username),
                ("TIMOCOM_PASSWORD", self.timocom_password),
            )
            if not value
        ]
        if missing:
            raise ValueError("Для запуска TimoCom-воркера задайте: " + ", ".join(missing))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
