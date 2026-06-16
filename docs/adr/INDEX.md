# ADR — индекс решений

Architecture Decision Records. **Читать по тегам**, а не подряд — это часть
дешёвого «map first». Один ADR = одно архитектурно значимое решение.

Формат файла: `adr/NNNN-краткое-имя.md`. Шаблон записи:
`# NNNN. Заголовок` · Статус (proposed/accepted/superseded) · Контекст ·
Решение · Последствия · Теги · Затронутые контексты.

| ID | Решение | Статус | Теги | Контексты |
|----|---------|--------|------|-----------|
| [0001](0001-alembic-naming-convention.md) | Стабильные имена констрейнтов через `NAMING_CONVENTION` | accepted | `infrastructure` `db` `alembic` `migrations` `sqlalchemy` | `freight-negotiation` |
| [0002](0002-unit-of-work-session-scope.md) | Транзакцией владеет `session_scope`; репозитории сессию не открывают | accepted | `infrastructure` `db` `unit-of-work` `sqlalchemy` `ports-and-adapters` | `freight-negotiation` |
| [0003](0003-audit-columns-on-every-table.md) | Аудит-колонки `created_at` / `updated_at` на каждой ORM-таблице | accepted | `infrastructure` `db` `orm` `observability` `audit` | `freight-negotiation` |
| [0004](0004-value-objects-as-jsonb.md) | Value object'ы хранятся как JSONB-документы в ORM | accepted | `infrastructure` `db` `orm` `value-objects` `jsonb` `postgresql` | `freight-negotiation` |
| [0005](0005-domain-strenum-as-native-pg-enum.md) | Доменные `StrEnum` — как native PostgreSQL `ENUM` | accepted | `infrastructure` `db` `orm` `enums` `postgresql` | `freight-negotiation` |
| [0006](0006-domain-events-via-outbox-serialization.md) | Доменные события — через outbox-сериализацию `(event_type, payload)` | accepted | `outbox` `events` `published-language` `evolution` `domain` | `freight-negotiation` |
| [0008](0008-outbox-relay-and-redis-streams-transport.md) | Outbox-релэй `FOR UPDATE SKIP LOCKED` + транспорт Redis Streams (envelope, DLQ) | accepted | `outbox` `events` `redis-streams` `transport` `infrastructure` | `freight-negotiation` |
| [0009](0009-repository-tests-on-real-postgres.md) | Тесты репозиториев — на реальном PostgreSQL: схема per session + `TRUNCATE` per test | accepted | `tests` `infrastructure` `db` `postgresql` `alembic` `pytest` | `freight-negotiation` |
| [0011](0011-email-gateway-acl-and-integration-events.md) | Gmail — ACL-адаптер внутри контекста; исходящее — через интеграционные события | accepted | `email` `gmail` `acl` `integration-events` `redis-streams` | `freight-negotiation` |
| [0012](0012-telegram-mirror-forum-topics-and-acl.md) | Telegram — зеркало переговоров: форумный топик на тред, ACL, send-only | accepted | `telegram` `mirror` `acl` `forum` `aiogram` `redis-streams` | `freight-negotiation` |
| [0013](0013-offer-hold-gate-and-manual-analysis.md) | Hold оффера — гейт только на триггере анализа; ручной запуск — интеграционное событие | accepted | `negotiation` `hold` `manual-analysis` `integration-events` `redis-streams` | `freight-negotiation` |
| [0014](0014-offer-terminal-verdicts-and-status-auto-hold.md) | Терминальные вердикты Accept/Decline и авто-Hold по статусам «нужен менеджер» | accepted | `negotiation` `offer` `verdict` `hold` `lifecycle` | `freight-negotiation` |
| [0015](0015-telegram-management-controls-hygiene-our-price.md) | Telegram — управление: интерактив карточки, гигиена топиков, число → `our_price` | accepted | `telegram` `management` `controls` `hygiene` `our-price` `aiogram` `polling` | `freight-negotiation` |
| [0016](0016-offer-born-on-hold-our-price-gate.md) | Новый оффер рождается на паузе; снятие паузы требует `our_price` | accepted | `offer` `hold` `pricing` `domain` | `freight-negotiation` |
| [0017](0017-offer-concurrent-writers-row-lock.md) | Конкурентные писатели `OfferContext` сериализуются row-lock'ом `FOR UPDATE` | accepted | `offer` `concurrency` `locking` `postgresql` `domain` | `freight-negotiation` |
| [0018](0018-offer-lifecycle-and-verdict-projection.md) | Две оси состояния оффера: `lifecycle` + проекция `last_verdict` | accepted | `offer` `lifecycle` `verdict` `domain` | `freight-negotiation` |

> Записывать сюда может человек вручную или /document-release в режиме
> промоушена.
