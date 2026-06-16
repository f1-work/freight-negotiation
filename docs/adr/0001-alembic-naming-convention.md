# 0001. Стабильные имена констрейнтов — через NAMING_CONVENTION в Base.metadata

Статус: accepted
Теги: `infrastructure` `db` `alembic` `migrations` `sqlalchemy`
Затронутые контексты: `freight-negotiation`

## Контекст

SQLAlchemy при автогенерации имён индексов, unique/check/foreign-key констрейнтов и
первичных ключей опирается на default-логику диалекта. Для PostgreSQL имя зависит от
порядка колонок, внутренних эвристик движка и иногда от версии SQLAlchemy. Последствия:
имена в двух прогонах autogenerate на чистой БД могут отличаться; ручной SQL
(`DROP INDEX …`, `ALTER TABLE … DROP CONSTRAINT …`) по имени становится ненадёжным;
ручные down-миграции ломаются после рефакторинга колонок.

## Решение

Фиксируем `NAMING_CONVENTION` на уровне `metadata` декларативного `Base`
(`src/app/platform/db/base.py`):

```
ix → ix_<table>_<column0>
uq → uq_<table>_<column0>
ck → ck_<table>_<constraint>
fk → fk_<table>_<column0>_<referred_table>
pk → pk_<table>
```

Convention применяется ко ВСЕМ моделям проекта через единственный `Base` и к миграциям
Alembic (`target_metadata = Base.metadata` в `alembic/env.py`).

## Последствия

Имена констрейнтов детерминированы и читаемы по самим именам колонок; ручной SQL,
ad-hoc индексы и down-миграции стабильны; дифф `alembic revision --autogenerate` не
«болтает» одни и те же констрейнты между прогонами. Цена: смена convention позже — это
дорогая миграция «массового переименования»; при семантической коллизии имён нужно явно
задать `name=` у такого индекса в модели.

## Отвергнутые альтернативы

- Полагаться на defaults SQLAlchemy — нестабильные имена.
- Post-processing генерируемых миграций (sed/regex над кодом) — хрупко и непрозрачно.
