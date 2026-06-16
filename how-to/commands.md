# Команды управления проектом

Операционные команды для разработки и эксплуатации: окружение, инфраструктура,
запуск процессов, база данных, очистка. Список живой — пополняется по мере
развития проекта.

Команды качества (ruff / mypy / pytest) здесь НЕ дублируются — они в README
(раздел «Тесты и качество») и в команде `/pr` (ворота перед PR).

Все `docker compose …` читают `.env` из корня проекта (порт БД — `POSTGRES_HOST_PORT`,
по умолчанию 5432). Перед запуском: `cp .env.example .env` и заполнить креды.

## Окружение

```bash
uv sync                       # установить зависимости из uv.lock (+ .venv)
cp .env.example .env          # затем заполнить креды: TimoCom, Gmail, Telegram, OpenAI
```

## Инфраструктура (postgres + redis)

```bash
docker compose up -d postgres redis        # поднять только инфраструктуру (dev)
docker compose ps                          # статус контейнеров
docker compose stop postgres redis         # остановить (контейнеры/данные сохраняются)
docker compose down                        # снести контейнеры (том с данными остаётся)
docker compose down -v                     # снести контейнеры + ТОМА (БД/Redis обнуляются)

# Прямой доступ (порт-независимо, через имя контейнера):
docker exec -it freight_negotiation_postgres psql -U app -d freight_negotiation
docker exec -it freight_negotiation_redis redis-cli
```

## База данных (миграции)

```bash
uv run alembic upgrade head                # накатить все миграции
uv run alembic current                     # текущая ревизия
uv run alembic history                     # история ревизий
uv run alembic downgrade -1                # откатить одну миграцию
```

Новая миграция — автогеном против ЧИСТОЙ scratch-БД (не руками; порт — как в `.env`):

```bash
docker exec freight_negotiation_postgres psql -U app -d postgres \
  -c 'CREATE DATABASE tc_scratch_NNNN;'
DATABASE_URL=postgresql+asyncpg://app:app@localhost:5432/tc_scratch_NNNN \
  uv run alembic upgrade head
DATABASE_URL=postgresql+asyncpg://app:app@localhost:5432/tc_scratch_NNNN \
  uv run alembic revision --autogenerate -m '...' --rev-id NNNN_slug
# применить, ПОВТОРНЫЙ autogenerate должен быть пуст (verify) → DROP DATABASE tc_scratch_NNNN
```

После добавления таблицы — внести её в `_CORE_TABLES` (`tests/conftest.py`) и
зарегистрировать модель в `src/app/platform/persistence/registry.py`.

## Шина событий (Redis Streams)

```bash
uv run python -m scripts.init_streams      # создать consumer-группы ДО старта продюсеров
```

## Запуск приложения (dev, процессы на хосте)

Порядок: инфраструктура → миграции → init_streams → процессы.

```bash
docker compose up -d postgres redis
uv run alembic upgrade head
uv run python -m scripts.init_streams

uv run python -m app.timocom.worker        # поллер биржи: офферы → агрегаты + события
uv run python -m app.email.worker          # Gmail-шлюз: welcome, входящие, отправка
uv run python -m app.negotiation.worker    # LLM-анализ входящих, применение вердиктов
uv run python -m app.telegram.worker       # зеркало + управление: топики, карточки, кнопки
uv run python -m app.api                   # HTTP-редактор фильтра поиска TimoCom (uvicorn)
```

Полный цикл одним скриптом (снос данных + рестарт всех процессов в фоне):

```bash
scripts/reset_dev.sh                        # clean → down -v → up → migrate → init_streams → старт процессов (логи в logs/)
scripts/stop_dev.sh                         # остановить хостовые процессы (контейнеры НЕ трогает)
tail -f logs/*.log                          # логи процессов
```

## Полный стек в Docker

```bash
docker compose --profile app up -d          # migrate + init-streams (one-shot) → 4 воркера + api
docker compose --profile app ps
docker compose --profile app logs -f
docker compose down                         # остановить весь стек
```

## Очистка dev-данных

```bash
uv run python -m scripts.clean_dev          # снести Telegram-топики прошлого прогона + данные БД (нужны Telegram-креды)
docker compose down -v                      # обнулить БД/Redis вместе с томами
```

## Seed данных

Отдельного сидера нет: офферы поступают в систему от ЖИВОГО поллера TimoCom
(`app.timocom.worker`) — он забирает офферы с биржи по поисковому фильтру
(правится через контекст `api`). Для чистого прогона «с нуля» —
`scripts/clean_dev.py` или `scripts/reset_dev.sh`.
