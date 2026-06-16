# 0009. Тесты репозиториев — на реальном PostgreSQL: чистая схема per session + TRUNCATE per test

Статус: accepted
Теги: `tests` `infrastructure` `db` `postgresql` `alembic` `pytest`
Затронутые контексты: `freight-negotiation` (инфраструктурные тесты в `tests/infrastructure/`)

## Контекст

Репозитории используют PG-специфичные возможности: `JSONB` (ADR-0004), native
`ENUM` (ADR-0005), `INSERT ... ON CONFLICT DO UPDATE/NOTHING` (UPSERT в
`OfferContextRepository`, идемпотентный append-only в `SqlAlchemyThreadRepository`)
и `SELECT ... FOR UPDATE` (row-lock на write-путях оффера).

«Универсальные» способы тестировать БД-слой (SQLite, in-memory, mock-сессия)
этих фич не покрывают и дают false-green: тест зелёный, а миграция или код в
продакшене падает.

Параллельно тесты обязаны быть независимыми друг от друга (никакого протекания
состояния между ними), быстрыми настолько, чтобы их гоняли локально перед
коммитом, и способными проверять commit-семантику (`ON CONFLICT`, `FOR UPDATE`) —
то есть допускать реальный `COMMIT` внутри теста.

## Решение

Тестируем на реальном PostgreSQL через отдельную БД `freight_negotiation_test`.
БД создаётся init-скриптом контейнера (`scripts/init-db.sql`); её DSN — в
`TEST_DATABASE_URL` (отдельно от прикладного `DATABASE_URL`, в рантайме не
используется).

Фикстура `db_engine` — session-scoped:

1. `DROP SCHEMA public CASCADE; CREATE SCHEMA public` — обнуляет тестовую БД.
2. `alembic upgrade head` через subprocess (см. ниже почему).
3. Возвращает `AsyncEngine`, прицепленный к свежей схеме.

Фикстура `db_session` — per-test:

1. Открывает `AsyncSession(bind=db_engine, expire_on_commit=False)`, отдаёт тесту.
2. После теста — `TRUNCATE outbox, negotiation_analyses, messages, threads,
   offer_contexts RESTART IDENTITY CASCADE`.

Сессия НЕ оборачивается в транзакцию: тесты вызывают `session.commit()` напрямую —
иначе нельзя протестировать `ON CONFLICT` и видимость `FOR UPDATE`.

Subprocess для Alembic обязателен. `get_settings()` — `@lru_cache(maxsize=1)`
(ADR-0002: конфиг только через эту функцию). Если бы `env.py` Alembic'а вызывался
в том же процессе, что pytest, кэш отдал бы `DATABASE_URL`, уже использованный
процессом тестов. Subprocess гарантирует, что `env.py` читает окружение с нуля.

## Последствия

Тесты ловят реальные несовместимости с PG (типы, констрейнты, поведение
`ON CONFLICT`, видимость `FOR UPDATE`); каждый тест видит чистую схему — нет
скрытых зависимостей от порядка выполнения; можно проверять commit-семантику,
включая видимость outbox-строк после фиксации.

Цена: стартап сессии — несколько секунд (DROP/CREATE + Alembic), на сессию
pytest это один раз. `TRUNCATE`-список ведётся вручную — добавил таблицу в
миграцию, добавь её в список в `tests/conftest.py`, иначе тесты начнут протекать
данными между прогонами. Нужен запущенный PG: локально — docker-compose, в CI —
service-контейнер. Subprocess Alembic требует команды `alembic` в PATH (есть под
`uv run`); иначе фикстура падает с понятным сообщением.

## Отвергнутые альтернативы

- SQLite / in-memory — не поддерживает наши PG-специфичные фичи, даёт false-green.
- Транзакция-per-test с rollback в фикстуре — тесты не могут проверять
  `COMMIT`-семантику; репозитории с `INSERT ... ON CONFLICT` ведут себя иначе под
  внешним rollback'ом.
- Testcontainers, поднимающий PG на каждый прогон — избыточно для локальной
  разработки рядом с docker-compose; вернёмся, если CI будет без рядом-стоящего PG.
- Alembic в том же процессе — конфликт `lru_cache` у `get_settings()` между
  процессом pytest и `env.py` Alembic'а.
