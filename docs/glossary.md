# Глоссарий (ubiquitous language)

Единый язык домена. Поиск по коду (Grep, шаг 3 протокола) ведётся ИМЕННО этими
терминами, поэтому термин = точная выборка.

Формат строки: `- **Term** — определение по-русски.` Сам **термин — на
английском** и СОВПАДАЕТ с идентификатором в коде (имя класса/события/функции).
Иначе запрос по глоссарному термину не найдёт код, и шаг «точные запросы»
протокола сломается. Записи группируются под заголовком контекста (`##`) и
подкатегории (`###`); при расхождении смысла между контекстами — отдельная
запись в каждой группе.

Почему список, а не таблица: ячейка «Определение» часто длинная, и
markdown-таблица в исходнике становится нечитаемой.

## freight-negotiation

### Агрегаты и сущности

- **AggregateRoot** — Базовый класс агрегата: копит доменные события в приватном
  буфере, отдаёт их через `pull_events()` с очисткой.
- **OfferContext** — Агрегат бизнес-данных грузового оффера TimoCom: маршрут
  (`loading`/`unloading`), `cargo`, требования к ТС (`VehicleProperties`), цена
  клиента, наша цена (`our_price`), контакт, состояние переговоров (`lifecycle` +
  `last_verdict`), пауза (`on_hold`). Историю переписки не хранит; на `Thread`
  ссылается только через `ThreadId`.
- **Thread** — Корень агрегата переписки вокруг оффера, канал-нейтральный (Gmail —
  частный случай источника). Хранит `Message` и `NegotiationAnalysis`; на
  `OfferContext` ссылается только через `OfferId`.
- **Message** — Принятое в `Thread` сообщение (входящее или исходящее). Входящее
  создаётся из `IncomingMessage` через `Message.from_incoming(...)`, исходящее —
  через `Message.create_outbound(...)`.
- **IncomingMessage** — Нормализованный вход из внешнего адаптера, ещё не `Message`:
  валидируется, дедуплицируется, привязывается к существующему `Thread`. Нового
  `Thread` не создаёт.
- **NegotiationAnalysis** — Результат LLM-анализа входящего сообщения в `Thread`;
  привязан к проанализированному `Message` через `message_id`. Добавление вызывает
  `NegotiationAnalysisAdded`.

### События

- **DomainEvent** — Базовый frozen-dataclass с `occurred_at` (UTC); от него
  наследуются все доменные события. Доставка — через outbox (ADR-0006).
- **ThreadCreated** — `Thread` создан фабрикой; несёт `thread_id`, `offer_id`.
- **ThreadExternalIdSet** — `Thread` получил внешний id переписки (например
  `gmail_thread_id`).
- **MessageAddedToThread** — В `Thread` добавлено `Message` (входящее или исходящее).
- **NegotiationAnalysisAdded** — В `Thread` добавлен `NegotiationAnalysis`; несёт
  вердикт. По нему application-слой применяет вердикт к `OfferContext`.
- **OfferContextCreated** — `OfferContext` создан фабрикой.
- **OfferLifecycleChanged** — Сменился `OfferContext.lifecycle`; несёт старое и
  новое значения (ADR-0018).
- **OfferLastVerdictChanged** — Сменилась проекция `OfferContext.last_verdict`;
  `old_verdict=None` — первый анализ (ADR-0018).
- **OfferOurPriceChanged** — Сменилась `OfferContext.our_price`; несёт старую и
  новую `OfferContextPrice`. Издаётся `update_our_price` при фактической смене
  (no-op при равенстве).
- **OfferContextHoldChanged** — Сменился `OfferContext.on_hold`; несёт старое и
  новое булево. Издаётся `place_on_hold` / `release_hold` при фактической смене
  (ADR-0016).

### Состояние оффера

- **OfferLifecycle** — Жизненный цикл переговоров: `active` → `accepted`/`declined`;
  терминальные состояния структурно без выхода, между ними переводят только команды
  менеджера (ADR-0018).
- **AnalysisVerdict** — Классификация последнего письма от LLM; хранится на оффере
  как проекция `last_verdict`. Вердикты из `lifecycle_target` (`accepted`/`declined`)
  дополнительно завершают `lifecycle` (ADR-0018).
- **on_hold** — Признак паузы `OfferContext`: гейтит автоматический анализ входящих.
  Новый оффер рождается на паузе; снятие требует `our_price` (ADR-0016).
- **our_price** — Наша цена по офферу (`OfferContextPrice`) — нижний порог торга; без
  неё пауза не снимается, установленную нельзя опустошить (ADR-0016).

### Исходы обработки

- **ProcessingResult** — Исход `MessageProcessingService.process`: `ADDED`,
  `ALREADY_PROCESSED`, `INVALID_MESSAGE`, `MANUAL_REVIEW_REQUIRED` (+ зарезервированный
  за app-слоем `SKIPPED_SELF`).
- **ProcessingOutcome** — Результат `MessageProcessingService.process`: `result` плюс
  опциональные `thread_id` / `message_id`.

### Цена (VO)

- **OfferContextPrice** — Денежный VO цены оффера: пара «сумма + валюта» либо пустое
  значение (`is_empty`).
- **NegotiationPrice** — Ценовой контекст переговоров из анализа LLM.
- **Currency** — Валюта денежного VO (ISO-код).

> На арифметику над деньгами — переезд на `Money` value object (правило PERMANENT).

### Идентификаторы

- **UUIDIdentity** — Базовый VO для UUID-идентификаторов.
- **OfferId** — UUID-идентификатор `OfferContext`.
- **ThreadId** — UUID-идентификатор `Thread`.
- **MessageId** — UUID-идентификатор `Message`.
- **NegotiationAnalysisId** — UUID-идентификатор `NegotiationAnalysis`.
- **TimocomId** — Внешний идентификатор оффера на платформе TimoCom.
- **ExternalMessageRef** — Внешняя ссылка сообщения (`source` + `external_message_id`);
  ключ дедупликации.

### Маршрут, груз, ТС, стороны

- **RoutePoint** — Точка маршрута (погрузка или выгрузка).
- **CargoInfo** — Характеристики груза.
- **VehicleProperties** — Все требования к ТС в одном VO (кузов / тип / сменный
  кузов / оснащение).
- **VehicleType** — Тип транспортного средства (справочник TimoCom).
- **VehicleBody** — Тип кузова (справочник TimoCom).
- **VehicleSwapBody** — Сменный кузов или контейнер (справочник TimoCom).
- **VehicleEquipment** — Оснащение транспорта (справочник TimoCom).
- **Customer** — Компания-заказчик оффера.
- **OfferContact** — Контактное лицо оффера.

### Атрибуты сообщений

- **MessageDirection** — Направление сообщения (`INBOUND` / `OUTBOUND`).
- **MessageSource** — Канал-источник сообщения (`TELEGRAM` / `EMAIL`).

### Сервисы и порты

- **ThreadRepository** — Порт хранения агрегата `Thread` (async): `exists_by_external_ref`,
  `find_by_external_thread_id`, `get`, `save`.
- **NegotiationAnalyzer** — Порт анализа переписки внешней LLM (async): принимает
  `Thread`, `OfferContext` и текущую дату, возвращает `NegotiationAnalysis`. Реализация —
  ACL-адаптер в `app`; домен про LLM/SDK не знает.
- **MessageProcessingService** — Доменный сервис приёма входящего: валидация → дедуп →
  resolve `Thread` → `Message.from_incoming` → `Thread.add_message` → `ThreadRepository.save`.
  Возвращает `ProcessingOutcome`; нового `Thread` не создаёт.
- **create_offer** — Доменный сервис со-создания: заводит `OfferContext` и его
  переговорный `Thread` как пару 1:1 (связь только по `OfferId`); оба агрегата пишут свои
  события (`OfferContextCreated`, `ThreadCreated`). Ни один агрегат не создаёт другой —
  координирует сервис.

### Доменные исключения

- **DomainError** — Базовое доменное исключение.
- **InvalidMessageError** — `IncomingMessage` не прошёл валидацию.
- **DomainValidationError** — Некорректный аргумент доменной команды или фабрики.
- **ThreadAlreadyAttachedError** — Попытка привязать к офферу второй тред (инвариант 1:1).
- **MessageNotFoundError** — Сообщение с данным идентификатором не найдено в треде.
- **DuplicateMessageError** — Сообщение с таким id или внешней ссылкой уже есть в треде.
- **DuplicateAnalysisError** — Анализ для этого входящего сообщения уже есть в треде.
- **OurPriceRequiredError** — Операция требует установленной `our_price` (ADR-0016).

> Писать сюда: человек вручную или /document-release (промоушен нового термина),
> в НАШЕМ формате.
