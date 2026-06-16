# 0005. Доменные StrEnum — как native PostgreSQL ENUM

Статус: accepted
Теги: `infrastructure` `db` `orm` `enums` `postgresql`
Затронутые контексты: `freight-negotiation`

## Контекст

Доменные перечисления (`OfferLifecycle`, `AnalysisVerdict`, `MessageDirection`,
`MessageSource`) — конечные множества состояний с понятной семантикой и небольшим числом
значений; в Python они уже `StrEnum`. В Postgres их можно хранить тремя способами:
текстовая колонка с `CHECK`-списком, native `ENUM`-тип или lookup-таблица. Выбор влияет
на эволюцию — что происходит при добавлении/переименовании значения.

## Решение

Хранить каждый домен-`StrEnum` как native PostgreSQL `ENUM`. Реализация — фабрика
`_enum_column(python_enum, name)` в `app/platform/persistence/models.py`:

- `sa.Enum(python_enum, name=...)` с `native_enum=True` — реальный PG-`ENUM`, не
  `VARCHAR + CHECK`;
- `values_callable=lambda obj: [m.value for m in obj]` — сохраняем `enum.value`
  (как в коде: `active`, `inbound`), а не `enum.name` (верхний регистр);
- `validate_strings=True` — отклоняет произвольную строку до отправки в БД.

PG-тип `analysis_verdict` объявлен один раз (`_ANALYSIS_VERDICT_ENUM`) и переиспользуется
на `offer_contexts.last_verdict` и `negotiation_analyses.status` — без дублирующего
CREATE TYPE.

## Последствия

Целостность данных гарантируется типом, а не CHECK-выражением; в дампе статусы читаются
строками на родном языке домена; размер на диске меньше `VARCHAR`. Цена: добавить
значение = `ALTER TYPE … ADD VALUE` (не транзакционно — отдельная ревизия/`op.execute`);
удалить/переименовать = пересоздание типа (дорого, делаем редко и осознанно); при
десятках значений `ENUM` начинает мешать — тогда переходим на lookup-таблицу отдельным
ADR.

## Отвергнутые альтернативы

- `VARCHAR` + `CHECK (… IN (…))` — список легко рассинхронизировать со `StrEnum`.
- Lookup-таблица — избыточная нормализация для маленьких enum'ов; вернёмся, если у
  значения появятся собственные атрибуты.
- Хранить `enum.name` (SQLAlchemy-default) — в БД токены в верхнем регистре, не
  совпадающие с тем, что использует бизнес-логика.
