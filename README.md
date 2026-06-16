# freight-negotiation

Автоматизация переговоров по грузовым офферам [TimoCom](https://www.timocom.com):
поллер забирает офферы с биржи, переписка с заказчиком идёт через общий
Gmail-ящик, каждое входящее письмо анализирует LLM (OpenAI), а вся переписка и
управление зеркалятся в Telegram-форум (топик на оффер, кнопки управления на
карточке).

> Проект переносится поэтапно. Перенесено: каркас (зависимости, dev-инфраструктура
> PostgreSQL + Redis), доменный слой `src/domain` (агрегаты `OfferContext`/`Thread`,
> value objects, события, сервисы), платформа `src/app/platform` (config, логирование,
> async-движок БД + `session_scope`), ORM-схема (модели пяти таблиц + миграция
> `0001_initial`) и слой персистентности: мапперы домен ↔ строки, репозитории офферов
> и тредов (UPSERT + запись событий в outbox, ADR-0006; row-lock `FOR UPDATE`,
> ADR-0017) с тестами на реальном PostgreSQL (ADR-0009), шина доменных событий:
> outbox-релэй (`FOR UPDATE SKIP LOCKED`) → Redis Stream → потребитель с DLQ
> (ADR-0008), контекст `timocom`: ACL-клиент биржи, маппер wire-JSON → домен, тик
> синхронизации с дедупом и воркер-поллер, контекст `api`: FastAPI-редактор
> поискового фильтра TimoCom (`GET`/`PUT /api/filters/` + HTML-редактор), и
> контекст `email`: Gmail-шлюз (ACL, ADR-0011) — приём (History API, двухстадийная
> очистка тела, `gmail_inbound_raw` для replay, доменная обработка входящих) и
> отправка (welcome на `ThreadCreated`, ответы цепочкой; роли-consumer'ы
> `email_core`/`email_outbound`, интеграционные события `OutboundMessage*`,
> `scripts/init_streams.py` для consumer-групп), и контекст `negotiation`:
> LLM-анализ входящего (OpenAI через порт `NegotiationAnalyzer`) → запись
> `NegotiationAnalysis` и авто-ответ по send-policy, с паузой менеджера (гейт
> `on_hold` + send-time re-check, ADR-0013); авто-Hold и применение вердикта к
> офферу (`OfferVerdictApplier`, ADR-0014/0018); ручной запуск ✉️
> (`ManualAnalysisRequested`, переотправка welcome в `email_core` и анализ вопреки
> паузе в `negotiation_manual`), и контекст `telegram` (ACL, ADR-0012/0015) —
> зеркало + управление: зеркало (send-only) даёт топик + карточку на тред, ленту
> переписки нужными ботами, сводки анализа и отказы отправки в System-топик; связи
> в `telegram_links` / `telegram_message_links` (миграция `0004`). Управление
> (ADR-0015, polling `system`-бота): ряд кнопок карточки `[✅][❌][⏸/▶][✉️]` —
> терминальные вердикты и Hold через агрегат, ✉️ публикует `ManualAnalysisRequested`;
> гигиена топиков и «число → `our_price`»; на `Offer*Changed` правит
> заголовок/карточку/кнопки + System-лог, закрытие топика — на кнопке ❌. На этом
> перенос почти завершён; разделы README и `ARCHITECTURE.md` растут вместе с кодом.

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

Инфраструктурным тестам (`tests/infrastructure/`) нужны запущенные PostgreSQL и
Redis: `TEST_DATABASE_URL` (схема накатывается alembic'ом на отдельную БД
`freight_negotiation_test`, ADR-0009) и `TEST_REDIS_URL` (тесты транспорта,
ADR-0008) — обе заданы в `.env.example`. Без `TEST_REDIS_URL` тесты транспорта
пропускаются; без поднятого `docker compose` БД-тесты упадут с понятным
сообщением.

То же гоняет CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)) на каждый
push/PR — там PostgreSQL и Redis поднимаются service-контейнерами.
