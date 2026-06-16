# ADR — индекс решений

Architecture Decision Records. **Читать по тегам**, а не подряд — это часть
дешёвого «map first». Один ADR = одно архитектурно значимое решение.

Формат файла: `adr/NNNN-краткое-имя.md`. Шаблон записи:
`# NNNN. Заголовок` · Статус (proposed/accepted/superseded) · Контекст ·
Решение · Последствия · Теги · Затронутые контексты.

| ID | Решение | Статус | Теги | Контексты |
|----|---------|--------|------|-----------|
| [0002](0002-unit-of-work-session-scope.md) | Транзакцией владеет `session_scope`; репозитории сессию не открывают | accepted | `infrastructure` `db` `unit-of-work` `sqlalchemy` `ports-and-adapters` | `freight-negotiation` |
| [0006](0006-domain-events-via-outbox-serialization.md) | Доменные события — через outbox-сериализацию `(event_type, payload)` | accepted | `outbox` `events` `published-language` `evolution` `domain` | `freight-negotiation` |
| [0016](0016-offer-born-on-hold-our-price-gate.md) | Новый оффер рождается на паузе; снятие паузы требует `our_price` | accepted | `offer` `hold` `pricing` `domain` | `freight-negotiation` |
| [0018](0018-offer-lifecycle-and-verdict-projection.md) | Две оси состояния оффера: `lifecycle` + проекция `last_verdict` | accepted | `offer` `lifecycle` `verdict` `domain` | `freight-negotiation` |

> Записывать сюда может человек вручную или /document-release в режиме
> промоушена.
