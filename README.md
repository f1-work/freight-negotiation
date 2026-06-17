# freight-negotiation

Автоматизация переговоров по грузовым офферам [TimoCom](https://www.timocom.com):
поллер забирает офферы с биржи, переписка с заказчиком идёт через общий
Gmail-ящик, каждое входящее письмо анализирует LLM (OpenAI), а вся переписка и
управление зеркалятся в Telegram-форум (топик на оффер, кнопки ⏸/▶/✉️ на
карточке).

## Что делает система

Путь одного оффера:

1. **Поиск.** Менеджер задаёт направления и требования к транспорту в веб-редакторе
   фильтра; поллер забирает с биржи TimoCom подходящие офферы по этому фильтру.
2. **Первый контакт.** На новый оффер система шлёт заказчику welcome-письмо через
   общий Gmail-ящик и заводит тред переписки.
3. **Переговоры.** Каждое входящее письмо разбирает LLM и — если оффер «в работе» и
   задана наша цена (нижний порог торга) — сам отвечает заказчику в рамках этого
   порога. Вердикт «нужен менеджер» ставит оффер на паузу и отдаёт ход человеку.
4. **Надзор и управление — в Telegram.** Вся переписка и состояние оффера зеркалятся
   в форумную супергруппу; менеджер прямо оттуда ставит/снимает паузу, задаёт цену,
   запускает анализ вручную и выносит вердикт ✅/❌.

> Новый оффер рождается **на паузе**: пока менеджер не задаст «нашу цену» и не снимет
> паузу (▶️), автопереговоры не идут — это страхует от ответов без нижнего порога торга.

### Управление в Telegram

Каждому офферу — свой форумный топик: закреплённая карточка с данными оффера и ряд
кнопок `✅ принять` · `❌ отказ` · `⏸/▶ пауза` · `✉️ анализ вручную`, а под ней —
зеркало переписки (welcome, входящие заказчика, наши ответы).

![Топик оффера: карточка с кнопками и лента переписки](docs/img/telegram-offer-topic.png)

Заголовок топика отражает состояние оффера словом и эмодзи (🆕 новый, ❌ отказ, …),
поэтому список топиков читается как доска переговоров. Отдельный System-топик
(«Logs&Analytics») собирает сводки анализа и системные события.

### Настройка поиска офферов

Какие офферы тянуть с биржи, задаётся в веб-редакторе фильтра (контекст `api`):
направления (страны и почтовые зоны погрузки/выгрузки) и требования к транспорту
(длина, вес, тип кузова). Поллер TimoCom работает по этому фильтру.

![Веб-редактор поискового фильтра TimoCom](docs/img/api-search-filter.png)

## Архитектура

DDD: чистый домен (`src/domain`) + приложение (`src/app`). Агрегаты пишут
доменные события в таблицу `outbox` той же транзакцией (ADR-0006); релэй в
каждом процессе публикует их в Redis Stream `domain_events` (ADR-0008), откуда
их читают независимые consumer-группы. At-least-once, корректность держит
идемпотентность handler'ов; перманентно падающие сообщения паркуются в
`domain_events:dlq`.

```
                 ┌──────────────────┐
 TimoCom API ───▶│ timocom worker   │─┐
                 └──────────────────┘ │ агрегаты + события (одна транзакция)
                 ┌──────────────────┐ ▼
 Gmail API  ◀───▶│ email worker     │─▶ PostgreSQL ──▶ outbox-релэй ──▶ Redis Stream
                 └──────────────────┘                                   domain_events
                 ┌──────────────────┐                                        │
 OpenAI     ◀───▶│ negotiation      │◀── группы: negotiation, ──────────────┤
                 │ worker           │    negotiation_manual                  │
                 └──────────────────┘                                        │
                 ┌──────────────────┐                                        │
 Telegram   ◀───▶│ telegram worker  │◀── группа: telegram ──────────────────┤
                 │ (зеркало + упр.)  │                                        │
                 └──────────────────┘    группы: email_core, ────────────────┘
                 ┌──────────────────┐    email_outbound (читает email worker)
 Браузер    ───▶│ api (uvicorn)    │── редактор фильтров TimoCom
                 └──────────────────┘
```

Пять процессов, один entrypoint на процесс — общаются только через шину
(общей БД и прямых вызовов между контекстами нет):

| Процесс | Модуль | Роль |
|---|---|---|
| timocom | `app.timocom.worker` | поллер биржи: новые офферы → агрегаты + события |
| email | `app.email.worker` | Gmail-шлюз: welcome, входящие, отправка |
| negotiation | `app.negotiation.worker` | LLM-анализ входящих, применение вердиктов |
| telegram | `app.telegram.worker` | зеркало + управление: топики, карточки, кнопки |
| api | `app.api` | HTTP-редактор фильтра поиска TimoCom |

## Структура репозитория

- [src/domain/](src/domain/) — чистый домен: агрегаты `OfferContext` и `Thread`,
  события, value objects; зависимостей от инфраструктуры нет.
- [src/app/platform/](src/app/platform/) — конфиг, БД, outbox-релэй,
  stream-consumer, логирование.
- [src/app/](src/app/) — контексты `timocom` / `email` / `negotiation` /
  `telegram` / `api`.
- [docs/INDEX.md](docs/INDEX.md) — указатель по всей документации (точка входа).
  Ключевое напрямую: [docs/adr/INDEX.md](docs/adr/INDEX.md) — архитектурные
  решения; [docs/glossary.md](docs/glossary.md) — термины;
  [docs/diagrams/context-map.md](docs/diagrams/context-map.md) — карта контекстов.
- [scripts/](scripts/) — `init_streams` (consumer-группы) и dev-скрипты
  (`reset_dev.sh` / `stop_dev.sh` / `clean_dev.py`).

## Стек

Python 3.12 · uv · FastAPI + uvicorn · PostgreSQL (asyncpg + SQLAlchemy async,
миграции alembic) · Redis (Streams) · pydantic · structlog · OpenAI · aiogram ·
Gmail API. Подробнее — [ARCHITECTURE.md](ARCHITECTURE.md).

## Быстрый старт (dev)

Требуются [uv](https://docs.astral.sh/uv/) и Docker.

```bash
uv sync                              # зависимости + .venv (по uv.lock)
cp .env.example .env                 # заполнить креды: TimoCom, Gmail, Telegram, OpenAI
docker compose up -d                 # только postgres + redis
uv run alembic upgrade head
uv run python -m scripts.init_streams
uv run python -m app.telegram.worker # и остальные процессы — по необходимости
```

Полный цикл одним скриптом (снос данных + рестарт всех процессов на хосте, логи
в `logs/`): `scripts/reset_dev.sh`; остановка — `scripts/stop_dev.sh`.

## Полный стек в Docker

```bash
docker compose --profile app up -d
```

Поднимает миграции и init-streams, затем четыре воркера и api под
`restart: unless-stopped`. Конфиг берётся из `.env`; `DATABASE_URL` и `REDIS_URL`
внутри сети compose перекрываются автоматически.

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
