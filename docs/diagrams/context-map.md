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
который читает поллер. Перенесён контекст `email` — Gmail-шлюз (ACL-адаптер,
ADR-0011): домен про Gmail не знает. Приём: входящие письма он приводит к
`IncomingMessage` и отдаёт домену (`MessageProcessingService`), публикуя
`MessageAddedToThread`. Отправка: роль `email_core` заводит welcome на
`ThreadCreated` и инициирует ответ-цепочку на `MessageAddedToThread(OUTBOUND)`,
роль `email_outbound` шлёт письмо через Gmail; результат разнесён интеграционными
событиями `OutboundMessage*` (прямой `XADD`, не доменный outbox). Перенесён
контекст `negotiation` — LLM-анализ входящего: на `MessageAddedToThread`
(INBOUND) зовёт OpenAI (порт `NegotiationAnalyzer`), пишет `NegotiationAnalysis`
и по send-policy — авто-ответ; гейт `on_hold`, send-time re-check, авто-Hold
(ADR-0013/0014); применяет вердикт к офферу (`NegotiationAnalysisAdded`) и слушает
ручной ✉️ (`ManualAnalysisRequested`). Перенесён контекст `telegram`
(ACL, ADR-0012/0015): зеркало + управление. Зеркало (send-only) отражает доменные
события в форумную супергруппу — топик+карточка на тред (`ThreadCreated`), лента
переписки (`MessageAddedToThread`), сводки анализа и отказы отправки в System-топик;
связи «тред↔топик↔карточка» и «сообщение↔зеркало» — в `telegram_links` /
`telegram_message_links`. Управление (ADR-0015, polling `system`-бота): ряд кнопок
карточки `[✅][❌][⏸/▶][✉️]` — терминальные вердикты/Hold через агрегат, ✉️ публикует
`ManualAnalysisRequested`; гигиена топиков и «число → `our_price`» — app-политика на
входе апдейта; на `Offer*Changed` правит заголовок/карточку/кнопки и пишет в
System-топик; закрытие топика — на кнопке ❌.

## Диаграмма
```mermaid
%% Узлы = bounded contexts; рёбра = тип DDD-отношения
%% (Customer/Supplier, Conformist, ACL, Published Language, ...).
graph LR
    api["api (HTTP-редактор фильтра)"]
    timocom["timocom (ACL-источник офферов)"]
    email["email (Gmail-шлюз, ACL)"]
    negotiation["negotiation (LLM-анализ)"]
    telegram["telegram (зеркало, ACL)"]
    core["freight-negotiation (доменное ядро)"]
    bus(["шина domain_events"])

    api -- "пишет timocom_search_filters" --> timocom
    timocom -- "ACL: wire-JSON → домен" --> core
    timocom -- "Published Language" --> bus
    email -- "ACL: Gmail → IncomingMessage" --> core
    email -- "Published Language" --> bus
    bus -- "подписка email_core / email_outbound" --> email
    bus -- "подписка negotiation / negotiation_manual" --> negotiation
    negotiation -- "ACL: LLM → анализ + авто-ответ; вердикт+авто-Hold → оффер" --> core
    bus -- "подписка telegram (зеркало + Offer*Changed)" --> telegram
    telegram -- "ACL: callback → оффер (Hold/вердикт/our_price)" --> core
    telegram -- "ManualAnalysisRequested (✉️)" --> bus
```

## Контракты событий

Первая редакция published-language. События определены в `src/domain/events.py`,
копятся в `AggregateRoot._domain_events`, выгружаются через `pull_events()`.
Сериализация на запись и обратное чтение фиксируют wire-формат `(event_type,
payload)` (ADR-0006). Транспорт уже на месте: outbox-релэй публикует конверты в
Redis Stream `domain_events`, потребители читают их consumer-группами (ADR-0008).
Подписчики-контексты: `email` (роль `email_core`) — welcome на `ThreadCreated`,
ответ-цепочка на `MessageAddedToThread`; `negotiation` — LLM-анализ на
`MessageAddedToThread` (+ авто-Hold выхода) и применение вердикта к офферу на
`NegotiationAnalysisAdded`; `telegram` (зеркало) — топик+карточка на
`ThreadCreated`, лента на `MessageAddedToThread`, System-сводка на
`NegotiationAnalysisAdded`, и (управление, ADR-0015) правка заголовка/карточки/
кнопок + System-лог на `Offer*Changed`; издаёт `ManualAnalysisRequested` (кнопка ✉️).

Поле `occurred_at` (ISO-8601, UTC) присутствует в каждом payload и в таблице ниже не
перечисляется — оно общее.

| Событие | Версия | Издатель | Подписчик(и) | Полезная нагрузка (поверх `occurred_at`) |
|---------|--------|----------|--------------|------------------------------------------|
| `ThreadCreated`            | v1 | `timocom` | `email` (`email_core`), `telegram` | `thread_id`, `offer_id` |
| `ThreadExternalIdSet`      | v1 | `freight-negotiation` | — | `thread_id`, `external_thread_id` |
| `MessageAddedToThread`     | v1 | `email` | `email` (`email_core`), `negotiation`, `telegram` | `thread_id`, `message_id` |
| `NegotiationAnalysisAdded` | v1 | `freight-negotiation` | `negotiation` (`OfferVerdictApplier`), `telegram` (System-сводка) | `thread_id`, `analysis_id`, `status` (`AnalysisVerdict`) |
| `OfferContextCreated`      | v1 | `timocom` | — | `offer_id` |
| `OfferLifecycleChanged`    | v1 | `freight-negotiation` | `telegram` (заголовок + снятие ✅/❌ + System-лог) | `offer_id`, `old_lifecycle`, `new_lifecycle` (`OfferLifecycle`) |
| `OfferLastVerdictChanged`  | v1 | `freight-negotiation` | `telegram` (заголовок + System-лог hold-trigger) | `offer_id`, `old_verdict?`, `new_verdict` (`AnalysisVerdict`) |
| `OfferOurPriceChanged`     | v1 | `freight-negotiation` | `telegram` (карточка + System-лог) | `offer_id`, `old_price`, `new_price` (`OfferContextPrice`) |
| `OfferContextHoldChanged`  | v1 | `freight-negotiation` | `telegram` (кнопки карточки + System-лог) | `offer_id`, `old_hold` (bool), `new_hold` (bool) |

### Интеграционные события email-канала (вне доменного outbox)

Граница процесса внутри контекста `email`, не доменные события: едут по тому же
стриму `domain_events` самоописываемым конвертом, но прямым `XADD` — в доменный
outbox/сериализатор НЕ попадают, иначе домен и сериализатор узнали бы про email
(ADR-0011). Несут `message_id` (id доменного OUTBOUND-сообщения) во всех трёх —
он привязывает `external_ref` и даёт идемпотентность отправки.

| Событие | Издатель (роль) | Подписчик (роль) | Полезная нагрузка (поверх `occurred_at`) |
|---------|-----------------|------------------|------------------------------------------|
| `OutboundMessageRequested` | `email` (`email_core`) | `email` (`email_outbound`) | `thread_id`, `message_id`, `to_email`, `subject`, `body`, `in_reply_to?`, `references?`, `external_thread_id?` |
| `OutboundMessageSent`      | `email` (`email_outbound`) | `email` (`email_core`) | `thread_id`, `message_id`, `external_thread_id`, `external_message_id`, `sent_at` |
| `OutboundMessageFailed`    | `email` (`email_outbound`) | `email` (`email_core`), `telegram` (System-лог) | `thread_id`, `message_id`, `reason` |

### Интеграционное событие ручного запуска (вне доменного outbox)

Команда-императив «прогнать анализ сейчас» (кнопка ✉️), а не доменный факт: едет по
тому же стриму прямым `XADD`, в доменный outbox не попадает (ADR-0013, по образцу
`OutboundMessage*`). Защита от дабл-сенда — Redis-замок `manual_analysis:<thread_id>`
(берёт издатель до `XADD`, снимает потребитель). Издатель — `telegram` (кнопка ✉️
на карточке оффера, ADR-0015).

| Событие | Издатель (роль) | Подписчик(и) (роль) | Полезная нагрузка (поверх `occurred_at`) |
|---------|-----------------|---------------------|------------------------------------------|
| `ManualAnalysisRequested` | `telegram` (кнопка ✉️) | `negotiation` (`negotiation_manual` — анализ без гейта), `email` (`email_core` — переотправка welcome, если переписка не началась) | `thread_id` |

> Правило DDD (PERMANENT): между контекстами — только события/ACL, без прямых
> вызовов и без общей БД.
