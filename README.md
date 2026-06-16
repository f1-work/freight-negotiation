# freight-negotiation

Автоматизация переговоров по грузовым офферам [TimoCom](https://www.timocom.com):
поллер забирает офферы с биржи, переписка с заказчиком идёт через общий
Gmail-ящик, каждое входящее письмо анализирует LLM (OpenAI), а вся переписка и
управление зеркалятся в Telegram-форум (топик на оффер, кнопки управления на
карточке).

> Проект переносится поэтапно. Перенесено: каркас (зависимости, dev-инфраструктура
> PostgreSQL + Redis), доменный слой `src/domain` (агрегаты `OfferContext`/`Thread`,
> value objects, события, сервисы), платформа `src/app/platform` (config, логирование,
> async-движок БД + `session_scope`) и ORM-схема: модели пяти таблиц + начальная
> миграция `0001_initial`. Репозитории и мапперы, шина событий и контексты приложения
> (timocom/email/negotiation/telegram/api) добавляются в следующих коммитах; разделы
> README и `ARCHITECTURE.md` растут вместе с кодом.

## Стек

Python 3.12 · uv · FastAPI + uvicorn · PostgreSQL (asyncpg + SQLAlchemy async,
миграции alembic) · Redis (Streams) · pydantic · structlog · OpenAI · aiogram ·
Gmail API. Подробнее — `ARCHITECTURE.md`.

## Быстрый старт (dev)

Требуются [uv](https://docs.astral.sh/uv/) и Docker.

```bash
uv sync                    # зависимости + .venv (по uv.lock)
cp .env.example .env       # dev-дефолтов достаточно для postgres + redis
docker compose up -d       # postgres + redis
```

## Тесты и качество

```bash
uv run pytest -q
uv run ruff check src tests scripts
uv run ruff format --check src tests scripts
uv run mypy src
```

То же гоняет CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)) на каждый
push/PR.
