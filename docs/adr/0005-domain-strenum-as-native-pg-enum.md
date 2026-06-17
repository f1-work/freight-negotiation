# 0005. Доменные StrEnum — как native PostgreSQL ENUM

Статус: accepted
Теги: `infrastructure` `db` `orm` `enums` `postgresql`
Затронутые контексты: `freight-negotiation`

## Контекст

Доменные перечисления (`OfferLifecycle`, `AnalysisVerdict`, `MessageDirection`,
`MessageSource`) — это конечные наборы состояний с понятной семантикой и небольшим
числом значений; в Python они уже `StrEnum`. В Postgres такой набор можно хранить тремя
способами: текстовой колонкой со списком в `CHECK`, native `ENUM`-типом или отдельной
lookup-таблицей. Выбор решает не столько «как лежит», сколько «что будет, когда значение
добавят или переименуют».

## Решение

Каждый доменный `StrEnum` храним как native PostgreSQL `ENUM`. Собирает колонку одна
фабрика — `_enum_column(python_enum, name)` в `app/platform/persistence/models.py`:

- `sa.Enum(python_enum, name=...)` с `native_enum=True` — это настоящий PG-`ENUM`, а не
  `VARCHAR + CHECK`;
- `values_callable=lambda obj: [m.value for m in obj]` — в БД едет `enum.value` (как в
  коде: `active`, `inbound`), а не `enum.name` в верхнем регистре;
- `validate_strings=True` — произвольная строка отсекается ещё до отправки в БД.

PG-тип `analysis_verdict` объявлен один раз (`_ANALYSIS_VERDICT_ENUM`) и переиспользован
на `offer_contexts.last_verdict` и `negotiation_analyses.status` — два отдельных
объявления с одним именем дали бы дублирующий `CREATE TYPE`.

## Последствия

Целостность держит сам тип, а не `CHECK`-выражение, которое надо не забыть обновить; в
дампе статусы читаются словами на родном языке домена, а не кодами; на диске такой
столбец компактнее `VARCHAR`. Цена — в эволюции: добавить значение это
`ALTER TYPE … ADD VALUE` (не транзакционно, отдельной ревизией через `op.execute`);
удалить или переименовать — это пересоздание типа (дорого, поэтому редко и осознанно). А
если у перечисления станет десятки значений, `ENUM` начнёт мешать — тогда отдельным ADR
переезжаем на lookup-таблицу.

## Отвергнутые альтернативы

- `VARCHAR` + `CHECK (… IN (…))` — список в БД легко разъезжается со `StrEnum` в коде.
- Lookup-таблица — лишняя нормализация для маленьких enum'ов; вернёмся к ней, когда у
  значения появятся собственные атрибуты.
- Хранить `enum.name` (дефолт SQLAlchemy) — в БД окажутся токены в верхнем регистре, не
  совпадающие с тем, что гоняет бизнес-логика.
