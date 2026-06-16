"""Общие фикстуры pytest.

Тестовая БД ОТДЕЛЬНАЯ от прикладной и задаётся переменной
``TEST_DATABASE_URL`` в ``.env``. На каждую сессию pytest:

  1. Сносим всё из тестовой БД (``DROP SCHEMA public CASCADE``).
  2. Накатываем ``alembic upgrade head`` через subprocess. Запуск
     отдельным процессом нужен, чтобы кэш настроек в env-окружении
     миграции не пересекался с процессом тестов (ADR-0009).
  3. Возвращаем ``AsyncEngine``, прицепленный к свежей схеме.

Каждый тест получает свою ``AsyncSession``, после теста все таблицы
очищаются. Чуть медленнее, чем оборачивать в транзакцию, зато тесты
могут проверять commit-семантику (``ON CONFLICT`` / ``FOR UPDATE``).
"""

from __future__ import annotations

import asyncio
import os
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from app.platform.config import Settings, get_settings
from app.platform.db.engine import create_session_factory

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Все таблицы — чистятся между тестами. Список ведётся вручную: добавил таблицу
# в миграцию — добавь сюда (ADR-0009). CASCADE снимает вопрос порядка по внешним
# ключам.
_CORE_TABLES = (
    "telegram_message_links, telegram_links, "
    "gmail_inbound_raw, timocom_search_filters, outbox, "
    "negotiation_analyses, messages, threads, offer_contexts"
)


@pytest.fixture(scope="session")
def settings() -> Settings:
    return get_settings()


@pytest.fixture(scope="session")
def test_database_url(settings: Settings) -> str:
    if not settings.test_database_url:
        pytest.fail(
            "Для запуска инфраструктурных тестов нужно задать TEST_DATABASE_URL "
            "в окружении или .env."
        )
    return settings.test_database_url


@pytest.fixture(scope="session")
def test_redis_url(settings: Settings) -> str:
    if not settings.test_redis_url:
        pytest.skip("Для тестов транспорта нужно задать TEST_REDIS_URL в окружении или .env.")
    return settings.test_redis_url


async def _drop_schema(url: str) -> None:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
            await conn.execute(text("CREATE SCHEMA public"))
    finally:
        await engine.dispose()


def _run_alembic_upgrade(url: str) -> None:
    """Запускает ``alembic upgrade head`` в чистом subprocess.

    Отдельный процесс гарантирует, что ``get_settings()`` внутри
    ``env.py`` Alembic'а читает окружение заново (``lru_cache`` в новом
    процессе пуст, ADR-0009).
    """
    env = os.environ.copy()
    env["DATABASE_URL"] = url
    result = subprocess.run(
        ["alembic", "upgrade", "head"],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            "alembic upgrade head завершился с ошибкой:\n"
            f"stdout:\n{result.stdout}\n"
            f"stderr:\n{result.stderr}"
        )


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def db_engine(test_database_url: str) -> AsyncIterator[AsyncEngine]:
    await _drop_schema(test_database_url)
    await asyncio.to_thread(_run_alembic_upgrade, test_database_url)

    engine = create_async_engine(test_database_url, future=True)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture(loop_scope="session")
async def db_session(db_engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """Одна сессия на тест; после теста таблицы очищаются TRUNCATE'ом.

    Тесты могут спокойно вызывать ``session.commit()`` — post-test
    TRUNCATE снесёт всё, что они записали.
    """
    async with AsyncSession(bind=db_engine, expire_on_commit=False) as session:
        yield session

    async with db_engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {_CORE_TABLES} RESTART IDENTITY CASCADE"))


@pytest_asyncio.fixture(loop_scope="session")
async def api_client(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> AsyncIterator[AsyncClient]:
    """HTTP-клиент над FastAPI-приложением `api`, привязанным к тестовой БД.

    `create_app(session_factory=...)` кладёт фабрику в `app.state` сразу (ASGI-
    транспорт lifespan не запускает). Зависимость от `db_session` гарантирует
    пост-тестовый TRUNCATE даже если тест писал только через HTTP.
    """
    # Импорт здесь, а не на уровне модуля: тянет FastAPI-приложение только когда
    # тест реально просит HTTP-клиент.
    from app.api.app import create_app

    app = create_app(session_factory=create_session_factory(db_engine))
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest_asyncio.fixture(loop_scope="session")
async def redis_client(test_redis_url: str) -> AsyncIterator[Redis]:
    """Чистый Redis на тест: FLUSHDB до и aclose после. Реальный Redis (не fakeredis)."""
    client: Redis = Redis.from_url(test_redis_url, decode_responses=True)
    await client.flushdb()
    try:
        yield client
    finally:
        await client.aclose()
