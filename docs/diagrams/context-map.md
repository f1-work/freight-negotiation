# Карта контекстов (context map)

Главный артефакт «map first»: какие bounded contexts существуют, их границы и
КОНТРАКТЫ СОБЫТИЙ между ними. Любой ресерч начинается отсюда.

## Контексты

Доменное ядро (shared model) перенесено: агрегаты `OfferContext` и `Thread` с
доменными событиями (`src/domain`). Перенесён контекст `timocom` — ACL-источник
офферов с биржи: публикует офферы в домен (`create_offer`), его события ингеста
(`OfferContextCreated`, `ThreadCreated`) уходят в шину (ADR-0008). Поисковый
фильтр биржи редактирует `api` — HTTP-интерфейс конфигурации того же контекста
(не отдельный контекст с общей БД): пишет синглтон `timocom_search_filters`,
который читает поллер. Перенесён приём контекста `email` — Gmail-шлюз
(ACL-адаптер, ADR-0011): домен про Gmail не знает; входящие письма он приводит к
`IncomingMessage` и отдаёт домену (`MessageProcessingService`), публикуя
`MessageAddedToThread`. Отправка email и контексты `negotiation` / `telegram`
добавляются по шагам переноса.

## Диаграмма
```mermaid
%% Узлы = bounded contexts; рёбра = тип DDD-отношения
%% (Customer/Supplier, Conformist, ACL, Published Language, ...).
graph LR
    api["api (HTTP-редактор фильтра)"]
    timocom["timocom (ACL-источник офферов)"]
    email["email (Gmail-шлюз, ACL)"]
    core["freight-negotiation (доменное ядро)"]
    bus(["шина domain_events"])

    api -- "пишет timocom_search_filters" --> timocom
    timocom -- "ACL: wire-JSON → домен" --> core
    timocom -- "Published Language" --> bus
    email -- "ACL: Gmail → IncomingMessage" --> core
    email -- "Published Language" --> bus
```

## Контракты событий

Первая редакция published-language. События определены в `src/domain/events.py`,
копятся в `AggregateRoot._domain_events`, выгружаются через `pull_events()`.
Сериализация на запись и обратное чтение фиксируют wire-формат `(event_type,
payload)` (ADR-0006). Транспорт уже на месте: outbox-релэй публикует конверты в
Redis Stream `domain_events`, потребители читают их consumer-группами (ADR-0008).
Подписчиков-контекстов пока нет — они (`telegram` / `email` / `negotiation`)
приедут на следующих шагах; колонка «Подписчик(и)» заполнится тогда.

Поле `occurred_at` (ISO-8601, UTC) присутствует в каждом payload и в таблице ниже не
перечисляется — оно общее.

| Событие | Версия | Издатель | Подписчик(и) | Полезная нагрузка (поверх `occurred_at`) |
|---------|--------|----------|--------------|------------------------------------------|
| `ThreadCreated`            | v1 | `timocom` | — | `thread_id`, `offer_id` |
| `ThreadExternalIdSet`      | v1 | `freight-negotiation` | — | `thread_id`, `external_thread_id` |
| `MessageAddedToThread`     | v1 | `email` | — | `thread_id`, `message_id` |
| `NegotiationAnalysisAdded` | v1 | `freight-negotiation` | — | `thread_id`, `analysis_id`, `status` (`AnalysisVerdict`) |
| `OfferContextCreated`      | v1 | `timocom` | — | `offer_id` |
| `OfferLifecycleChanged`    | v1 | `freight-negotiation` | — | `offer_id`, `old_lifecycle`, `new_lifecycle` (`OfferLifecycle`) |
| `OfferLastVerdictChanged`  | v1 | `freight-negotiation` | — | `offer_id`, `old_verdict?`, `new_verdict` (`AnalysisVerdict`) |
| `OfferOurPriceChanged`     | v1 | `freight-negotiation` | — | `offer_id`, `old_price`, `new_price` (`OfferContextPrice`) |
| `OfferContextHoldChanged`  | v1 | `freight-negotiation` | — | `offer_id`, `old_hold` (bool), `new_hold` (bool) |

> Правило DDD (PERMANENT): между контекстами — только события/ACL, без прямых
> вызовов и без общей БД.
