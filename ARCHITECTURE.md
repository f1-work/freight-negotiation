# Архитектура

Высокоуровневый обзор системы. Детальная карта ограниченных контекстов —
в `docs/diagrams/context-map.md`; обоснования решений — в `docs/adr`. Этот
файл — точка входа, а не дубль карты и не реестр решений.

## Стек

- Python 3.12, менеджер пакетов — uv.
- API: FastAPI + uvicorn.
- БД: PostgreSQL через asyncpg + SQLAlchemy (async); миграции — alembic.
- Шина событий: Redis Streams (transactional outbox + consumer-группы).
- Внешние интеграции: TimoCom API, Gmail API, OpenAI, Telegram (aiogram).
- Конфиг и валидация: pydantic + pydantic-settings.
- Логирование: structlog.

## Слои (src-layout)

Два top-level пакета под `src/`:

- `domain` — доменный слой (DDD): агрегаты, value objects, доменные события.
  Не зависит ни от инфраструктуры, ни от `app`.
- `app` — прикладной слой и ввод-вывод: API, адаптеры к БД и внешним
  сервисам, сборка зависимостей.

Направление зависимостей: `app` → `domain`, и никогда наоборот.

## Доменная модель

Два агрегата, связанные только по идентификаторам (без прямых ссылок):

- `OfferContext` — бизнес-данные оффера (маршрут, груз, цены, контакт) и
  состояние переговоров на двух осях: `lifecycle` (`active`/`accepted`/`declined`)
  и проекция `last_verdict` (ADR-0018). Рождается на паузе; снятие паузы требует
  `our_price` (ADR-0016).
- `Thread` — переписка по офферу: сообщения и результаты LLM-анализа. Дедуп и
  привязка внешних ссылок — инварианты самого корня.

Каждое изменение состояния агрегат фиксирует доменным событием
(`OfferLifecycleChanged`, `MessageAddedToThread`, …) и буферизует его;
application-слой забирает события через `pull_events` и публикует наружу.
Доменные сервисы: `create_offer` (со-создание пары оффер↔тред 1:1) и
`MessageProcessingService` (приём входящего в существующий тред).

## Платформа (app/platform)

Инфраструктурная основа, на которую опираются контексты:

- `config` — `Settings` (pydantic-settings): конфиг из окружения/`.env`, единый
  источник через `get_settings()`. Настройки контекстов добавляются по мере их
  переноса.
- `logging` — structlog (console/JSON) плюс мост со стандартным `logging`.
- `db` — асинхронный SQLAlchemy-движок и `session_scope`: одна транзакция на
  use case (commit-on-success / rollback-on-error); репозитории получают сессию
  снаружи и сами её не открывают (ADR-0002).
- `persistence` — ORM-модели, мапперы домен ↔ строки и репозитории
  (`OfferContextRepository`, `SqlAlchemyThreadRepository`). Репозиторий делает
  UPSERT агрегата и той же транзакцией пишет его события (`pull_events`) в
  `outbox` (ADR-0006); write-пути берут row-lock `FOR UPDATE` (ADR-0017).
- `events` — шина доменных событий поверх outbox. Сериализация в пару
  `(event_type, payload)` — стабильный wire-контракт (ADR-0006); `OutboxRelay`
  читает неотправленные строки `FOR UPDATE SKIP LOCKED` и публикует конверты в
  Redis Stream `domain_events`, `StreamConsumer` потребляет их через
  consumer-группы с ack-after-success и DLQ для poison-сообщений (ADR-0008).
- `runtime` — жизненный цикл воркер-процесса: `run_until_shutdown` (TaskGroup +
  гашение по SIGTERM/SIGINT, fail-fast при падении задачи).

## Модель данных

Источник истины схемы — миграции alembic (`alembic/versions/`); ORM-модели —
в `app/platform/persistence/models.py`. Пять таблиц ядра: `offer_contexts`,
`threads`, `messages`, `negotiation_analyses` (представление агрегатов и сущностей
домена) и `outbox` (транзакционная публикация событий, ADR-0006).

ORM — это не домен: мапперы (`app/platform/persistence/mappers.py`) переводят
домен ↔ строки. Ключевые решения схемы: имена констрейнтов через
`NAMING_CONVENTION` (ADR-0001); audit-колонки `created_at` / `updated_at` на
каждой таблице; составные value object'ы как `JSONB` (ADR-0004);
доменные `StrEnum` как native PostgreSQL `ENUM` (ADR-0005).

Репозитории тестируются на реальном PostgreSQL (`tests/infrastructure/`): чистая
схема через alembic на сессию pytest, `TRUNCATE` между тестами — чтобы ловить
поведение `JSONB`, native `ENUM`, `ON CONFLICT` и `FOR UPDATE`, а не его
имитацию (ADR-0009).

## Контексты приложения (app/<context>)

Поверх платформы живут ограниченные контексты — каждый владеет своим вводом-выводом
и общается с ядром только через домен и события (без общей БД между контекстами).

- `timocom` — источник офферов с биржи TimoCom. ACL-клиент (`client`) и маппер
  (`mapper`) переводят wire-JSON биржи в доменные объекты best-effort (ни один оффер
  не теряем: недостающие поля — placeholder, кривая цена — пустая, всё под WARN).
  Тик синхронизации (`sync`) дедуплицирует по `timocom_id`, заводит пару оффер↔тред
  через `create_offer` и сохраняет её; события ингеста уходят в outbox и дальше по
  шине. Поисковый запрос к бирже хранится строкой-синглтоном `timocom_search_filters`
  (wire-формат, редактируется через `api`). Воркер (`worker`) крутит poll-loop рядом
  с outbox-релэем в одном процессе.
- `api` — FastAPI-процесс: `GET`/`PUT /api/filters/` для редактирования поискового
  фильтра TimoCom (синглтон-строка `timocom_search_filters`) и раздача HTML-редактора
  из той же точки (same-origin). Тонкая граница: Pydantic-схема валидирует
  wire-формат на входе, доступ к данным — через репозиторий timocom. Доменных событий
  не публикует и не потребляет.
- `email` — **Gmail-шлюз** (ACL-адаптер, ADR-0011): домен про Gmail не знает. Две
  стороны:
  - *Приём.* Инкрементальное чтение через History API (watermark в Redis, full-resync
    при протухании) → двухстадийная очистка тела (Gmail-маппер, затем вычитание
    известного прошлого треда) → гард self-ingest → сохранение raw+cleaned в
    `gmail_inbound_raw` для replay → доменный `MessageProcessingService` (дедуп; входящее
    не создаёт `Thread`).
  - *Отправка* — две роли-consumer'а над тем же стримом. `email_core` заводит welcome на
    `ThreadCreated` и ответ-цепочку на `MessageAddedToThread(OUTBOUND)` (RFC
    `In-Reply-To`/`References` по `Message-ID` входящего); `email_outbound` шлёт через
    Gmail под `SETNX`-гардом. Отправка неидемпотентна, поэтому «send» и запись результата
    в `Thread` разнесены интеграционными `OutboundMessage*` (прямой `XADD`, не outbox).
  - *Ручной ✉️.* `email_core` слушает `ManualAnalysisRequested`: если переписка не
    началась, переотправляет welcome тем же `message_id`. Consumer-группы заводит
    `scripts/init_streams.py` на хвосте стрима до старта продюсеров (ADR-0008).
- `negotiation` — **LLM-анализ переписки** (consumer-группы `negotiation` и
  `negotiation_manual` над тем же стримом):
  - *Анализ.* На `MessageAddedToThread(INBOUND)` зовёт OpenAI через доменный порт
    `NegotiationAnalyzer` (ACL-адаптер `llm/`: клиент SDK, сборка промта, парсинг строгого
    JSON с консервативным фолбэком), пишет `NegotiationAnalysis` и по детерминированной
    send-policy создаёт OUTBOUND-ответ — всё одним `Thread.save`. LLM-вызов вне транзакции
    (медленный), запись — в транзакции; идемпотентность по `message_id`.
  - *Пауза менеджера.* Гейт `on_hold` на триггере анализа + send-time re-check в
    транзакции persist (ADR-0013).
  - *Вердикты.* «Нужен менеджер» (`HOLD_TRIGGER`) → авто-Hold + подавление ответа; на
    `NegotiationAnalysisAdded` `OfferVerdictApplier` применяет вердикт к офферу
    (`last_verdict` + терминальный lifecycle, ADR-0014/0018).
  - *Ручной ✉️.* `ManualAnalysisRequested` (`negotiation_manual`) гоняет тот же анализ
    вопреки паузе/статусу, под Redis-замком от дабл-сенда. Запуск ✉️ и терминальные
    вердикты ✅/❌ инициирует Telegram-управление (ADR-0015).
- `telegram` — **зеркало + управление переговорами** (ACL, ADR-0012/0015; consumer-группа
  `telegram` над тем же стримом). Три бота (`system`/`manager`/`customer`):
  - *Зеркало (send-only).* `ThreadCreated` → топик + закреплённая карточка (рендер из
    `OfferContext`) с рядом кнопок; `MessageAddedToThread` → лента (INBOUND ботом
    `customer`, OUTBOUND ботом `manager`); `NegotiationAnalysisAdded` → сводка в
    System-топик; `OutboundMessageFailed` (raw, ADR-0011) → запись об отказе отправки.
  - *Управление* (ADR-0015, polling `system`-бота в той же `TaskGroup`). Ряд кнопок
    карточки `[✅][❌][⏸/▶][✉️]` — терминальные вердикты и Hold через агрегат
    (`OfferControls.on_callback`), ✉️ публикует `ManualAnalysisRequested`; гигиена топиков
    (удалить чужое) и «число → `our_price`» — app-политика на входе апдейта; на
    `Offer*Changed` fan-out handler'ы правят заголовок/карточку/кнопки и пишут в
    System-топик; закрытие топика — app-действие на кнопке ❌.
  - *Связи и устойчивость.* «тред↔топик↔карточка» и «сообщение↔зеркало» —
    инфраструктурные таблицы `telegram_links` / `telegram_message_links` (домен о них не
    знает; чекпоинты resume-ladder, дедуп по `thread_id`/`message_id`). Внешний вызов вне
    транзакции, чекпоинт — сразу после; flood control — `RetryingBot`.

## Рантайм и запуск

Пять процессов, один entrypoint на процесс; между контекстами — только шина
(Redis Streams), общей памяти и прямых вызовов нет:

| Процесс | Модуль | Роль |
|---|---|---|
| timocom | `app.timocom.worker` | поллер биржи: новые офферы → агрегаты + события |
| email | `app.email.worker` | Gmail-шлюз: welcome, приём входящих, отправка |
| negotiation | `app.negotiation.worker` | LLM-анализ входящих, применение вердиктов |
| telegram | `app.telegram.worker` | зеркало + управление: топики, карточки, кнопки |
| api | `app.api` | HTTP-редактор фильтра поиска TimoCom |

Релэй и stream-consumer живут внутри каждого процесса-потребителя; `init_streams`
создаёт consumer-группы ДО старта продюсеров — `XGROUP CREATE '$'` не видит
прошлых событий (ADR-0008). Два режима запуска:

- **dev (процессы на хосте):** `docker compose up -d` (postgres + redis), затем
  `alembic upgrade head`, `python -m scripts.init_streams` и нужные `python -m
  app.<...>`. Полный цикл одним скриптом (снос данных + рестарт процессов в фоне,
  логи в `logs/`): `scripts/reset_dev.sh`; остановка — `scripts/stop_dev.sh`.
- **полный стек в Docker:** `docker compose --profile app up -d` — один образ
  (`Dockerfile`) на все процессы; `migrate` и `init-streams` — одноразовые шаги
  (`depends_on: service_completed_successfully`), воркеры + api под
  `restart: unless-stopped`.
