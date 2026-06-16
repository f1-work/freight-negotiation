# project-name

> TODO: замените имя и это описание на свои (и поля `name` / `description` в
> `pyproject.toml`). Это шаблон проекта — стек, правила и флоу уже настроены,
> осталось наполнить кодом.

Шаблон для старта нового проекта на Python: FastAPI + Postgres + uv, с готовым
слоем правил (конституция, code-style, ADR) и фиксированным флоу разработки.

## Быстрый старт

```bash
uv sync        # поставить зависимости и создать .venv
```

Нужны Python 3.12+ и [uv](https://docs.astral.sh/uv/).

## Стек

Python 3.12 · uv · FastAPI + uvicorn · PostgreSQL (asyncpg + SQLAlchemy async,
миграции alembic) · pydantic · structlog. Подробнее — `ARCHITECTURE.md`.

## Структура

```
src/app/        прикладной слой и ввод-вывод (API, адаптеры)
src/domain/     доменный слой (DDD): агрегаты, value objects, события
tests/          тесты
scripts/        служебные скрипты (seed и пр.)
docs/           знаниевый слой: ADR, глоссарий, карта контекстов, workflow
how-to/         операционные команды проекта
.rules/         обязательные правила оформления кода
CLAUDE.md       конституция: правила для AI-агента и флоу (PERMANENT-регион)
```