"""Юнит-тесты `Settings`: обязательность DATABASE_URL и дефолты (без БД)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.platform.config import Environment, LogFormat, Settings


def test_database_url_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    # `_env_file=None` отключает чтение .env, monkeypatch снимает переменную из
    # окружения — остаётся «голый» конфиг без DATABASE_URL.
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_defaults_applied_with_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    # TEST_DATABASE_URL присутствует в окружении инфра-тестов и CI — снимаем,
    # чтобы проверить именно дефолт поля (None), а не подхваченное значение.
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    settings = Settings(
        _env_file=None,
        database_url="postgresql+asyncpg://app:app@localhost/db",
    )

    assert settings.env is Environment.DEVELOPMENT
    assert settings.log_format is LogFormat.CONSOLE
    assert settings.db_echo is False
    assert settings.test_database_url is None
