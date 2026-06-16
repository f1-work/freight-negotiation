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

    # --- Email-шлюз (Gmail): OAuth refresh-token + общий ящик (worker `email`) ---
    gmail_oauth_client_id: str = Field(default="", description="OAuth client_id приложения Gmail.")
    gmail_oauth_client_secret: str = Field(
        default="", description="OAuth client_secret приложения Gmail."
    )
    gmail_oauth_refresh_token: str = Field(
        default="",
        description="OAuth refresh-token общего ящика (в secret-store/env, не файлом).",
    )
    gmail_token_uri: str = Field(
        default="https://oauth2.googleapis.com/token",
        description="Token endpoint OAuth для обновления access-token.",
    )
    gmail_sender_email: str = Field(default="", description="Адрес общего ящика (From).")
    gmail_user_id: str = Field(
        default="me",
        description="userId в Gmail API; для одного ящика — 'me'.",
    )
    gmail_history_poll_interval: float = Field(
        default=15.0,
        description="Период (сек) опроса Gmail History API во входящем воркере.",
    )
    gmail_inbound_max_results: int = Field(
        default=100,
        description="Лимит писем за один full-resync при протухшем historyId.",
    )
    gmail_send_max_attempts: int = Field(
        default=5,
        description="Сколько раз пытаться отправить письмо до OutboundMessageFailed.",
    )
    email_relay_batch_size: int = Field(
        default=10,
        description="Размер батча outbox-релэя в email-воркере.",
    )
    # Consumer-группы email-шлюза поверх того же стрима domain_events (ADR-0011).
    email_consumer_group_core: str = Field(
        default="email_core",
        description="Группа роли email_core (welcome-триггер + применение результата отправки).",
    )
    email_consumer_group_outbound: str = Field(
        default="email_outbound",
        description="Группа роли email_outbound (Gmail-отправка).",
    )
    email_consumer_name: str = Field(
        default="email-worker",
        description="Имя единственного consumer'а в email-группах.",
    )
    welcome_subject: str = Field(
        default="Ваш грузовой оффер на TimoCom",
        description="Статическая часть темы welcome (перед ней — [timocom_id]).",
    )

    # --- LLM-анализ переговоров (OpenAI; worker `negotiation`) ---
    openai_api_key: str = Field(default="", description="API-ключ OpenAI для LLM-анализа.")
    openai_model: str = Field(
        default="gpt-5.4-mini",
        description="Модель OpenAI для анализа переписки.",
    )
    openai_timeout: float = Field(
        default=30.0,
        description="Таймаут запроса к OpenAI (сек).",
    )
    negotiation_confidence_threshold: float = Field(
        default=0.7,
        description="Порог уверенности анализа для авто-отправки ответа кастомеру.",
    )
    negotiation_consumer_group: str = Field(
        default="negotiation",
        description="Группа роли negotiation (анализ входящего + авто-ответ по политике).",
    )
    negotiation_consumer_name: str = Field(
        default="negotiation-worker",
        description="Имя единственного consumer'а в группе negotiation.",
    )
    negotiation_relay_batch_size: int = Field(
        default=10,
        description="Размер батча outbox-релэя в negotiation-воркере.",
    )
    # Ручной запуск анализа ✉️ (ADR-0013): отдельная группа + Redis-замок от дабл-сенда.
    negotiation_manual_consumer_group: str = Field(
        default="negotiation_manual",
        description="Группа потребителя интеграционного события ManualAnalysisRequested.",
    )
    negotiation_manual_consumer_name: str = Field(
        default="negotiation-manual-worker",
        description="Имя единственного consumer'а в группе negotiation_manual.",
    )
    manual_analysis_lock_ttl: int = Field(
        default=45,
        description=(
            "TTL (сек) Redis-замка manual_analysis:<thread_id> от дабл-сенда ✉️. "
            "Заведомо больше типичного LLM+отправка; при сбое воркера барьер сам "
            "освобождается по этому TTL."
        ),
    )

    # --- Telegram-зеркало (worker `telegram`): три send-only бота + форум ---
    telegram_system_bot_token: str = Field(
        default="", description="Токен бота `system` (админ: топики, карточка, System-лог)."
    )
    telegram_manager_bot_token: str = Field(
        default="", description="Токен бота `manager` (зеркало наших OUTBOUND-сообщений)."
    )
    telegram_customer_bot_token: str = Field(
        default="", description="Токен бота `customer` (зеркало входящих сообщений клиента)."
    )
    telegram_chat_id: int = Field(
        default=0,
        description="chat_id супергруппы-форума, где зеркало материализует топики.",
    )
    telegram_system_topic_id: int = Field(
        default=0,
        description="message_thread_id System-топика для сводок анализа/событий; 0 → вывод выкл.",
    )
    telegram_consumer_group: str = Field(
        default="telegram",
        description="Группа роли telegram-зеркала над стримом domain_events.",
    )
    telegram_consumer_name: str = Field(
        default="telegram-worker",
        description="Имя единственного consumer'а в группе telegram.",
    )
    telegram_relay_batch_size: int = Field(
        default=10,
        description="Размер батча outbox-релэя в telegram-воркере.",
    )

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

    def require_email(self) -> None:
        """Проверяет конфигурацию email-шлюза на старте email-воркера.

        Не глобальный валидатор: инфраструктурным тестам почта не нужна, и они не
        должны падать из-за её отсутствия.
        """
        missing = [
            name
            for name, value in (
                ("REDIS_URL", self.redis_url),
                ("GMAIL_OAUTH_CLIENT_ID", self.gmail_oauth_client_id),
                ("GMAIL_OAUTH_CLIENT_SECRET", self.gmail_oauth_client_secret),
                ("GMAIL_OAUTH_REFRESH_TOKEN", self.gmail_oauth_refresh_token),
                ("GMAIL_SENDER_EMAIL", self.gmail_sender_email),
            )
            if not value
        ]
        if missing:
            raise ValueError("Для запуска email-воркера задайте: " + ", ".join(missing))

    def require_negotiation(self) -> None:
        """Проверяет конфигурацию negotiation-воркера на старте.

        DATABASE_URL уже обязателен глобально (`_require_runtime_fields`); здесь —
        транспорт и ключ LLM. Не глобальный валидатор: инфраструктурным тестам
        OpenAI не нужен (LLM подменяется фейком).
        """
        missing = [
            name
            for name, value in (
                ("REDIS_URL", self.redis_url),
                ("OPENAI_API_KEY", self.openai_api_key),
            )
            if not value
        ]
        if missing:
            raise ValueError("Для запуска negotiation-воркера задайте: " + ", ".join(missing))

    def require_telegram(self) -> None:
        """Проверяет конфигурацию telegram-зеркала на старте бот-процесса.

        Не глобальный валидатор: инфраструктурным тестам Telegram не нужен (боты
        подменяются фейком). `telegram_chat_id == 0` трактуется как «не задан».
        """
        missing = [
            name
            for name, value in (
                ("REDIS_URL", self.redis_url),
                ("TELEGRAM_SYSTEM_BOT_TOKEN", self.telegram_system_bot_token),
                ("TELEGRAM_MANAGER_BOT_TOKEN", self.telegram_manager_bot_token),
                ("TELEGRAM_CUSTOMER_BOT_TOKEN", self.telegram_customer_bot_token),
                ("TELEGRAM_CHAT_ID", self.telegram_chat_id),
            )
            if not value
        ]
        if missing:
            raise ValueError("Для запуска telegram-воркера задайте: " + ", ".join(missing))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
