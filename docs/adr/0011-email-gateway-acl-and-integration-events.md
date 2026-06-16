# 0011. Gmail — ACL-адаптер внутри контекста; исходящее — через интеграционные события

Статус: accepted
Теги: `email` `gmail` `acl` `integration-events` `redis-streams`
Затронутые контексты: `freight-negotiation` (контекст `email`)

## Контекст

Домен канал-нейтрален: email-специфика (`to_email`, тема, `gmail_thread_id`) не
должна попадать в агрегаты. При этом нужен живой канал: приветственное письмо при
создании треда, ответы контрагенту в ту же почтовую цепочку, приём входящих.
Отправка письма неидемпотентна и нетранзакционна относительно нашей БД — это
главная сила, вокруг которой построено решение.

## Решение

Gmail — ACL-адаптер внутри контекста (`app/email/`), не отдельный bounded context.
Домен про Gmail не знает; тот же принцип распространяется на любой внешний источник
(маппер TimoCom построен по этому же образцу).

- Транспорт — тот же Redis Stream `domain_events`, новые consumer-группы
  (`email_core`, `email_outbound`). Интеграционные события
  `OutboundMessageRequested` / `OutboundMessageSent` / `OutboundMessageFailed`
  публикуются прямым `XADD` и в доменный outbox не попадают — иначе домен и
  сериализатор узнали бы про email.
- Welcome — app-политика на `ThreadCreated`: рендер темы и тела →
  `OutboundMessageRequested` с готовым текстом (шлюз ничего не достраивает).
- Отправка и применение результата разнесены событием, потому что `send`
  неидемпотентен: схлопывание «send + запись в БД» в один шаг переотправляло бы
  письмо при сбое БД после успешного `send`. Роль `email_outbound` шлёт письмо
  (гард `SETNX` от повторной отправки) и публикует `OutboundMessageSent`; роль
  `email_core` по нему делает `set_external_thread_id` +
  `add_message(create_outbound(...))` — идемпотентно, дедуп по `external_ref`.
- Вход — Gmail History API с watermark `historyId` в Redis (full-resync при
  протухании); письмо → `GmailMapper` → `IncomingMessage` → доменный
  `MessageProcessingService` (дедуп по `external_ref`; входящее никогда не создаёт
  `Thread`). Сырое и очищенное тело сохраняются в `gmail_inbound_raw` для replay:
  regex-чистка необратима.
- Ответы цепочкой: триггер — `MessageAddedToThread` с `direction=OUTBOUND`. Цепочку
  у получателя склеивают RFC-заголовки `In-Reply-To` / `References` по `Message-ID`
  его письма; Gmail `threadId` работает только в нашем ящике. Поэтому RFC
  `Message-ID` входящих хранится в `gmail_inbound_raw` и подставляется в ответ.
  После подтверждения отправки `email_core` привязывает `gmail_message_id` к
  доменному сообщению через `Thread.attach_external_ref`. Идемпотентность ответа —
  `SETNX reply:sent:{message_id}` с TTL; тема нормализуется до одного префикса `Re:`.

## Последствия

Домен остаётся канал-нейтральным; новый канал — это новый адаптер по тому же
образцу, без правок ядра. Цена: OAuth refresh-token требует эксплуатационного
внимания (в testing-режиме протухает примерно за неделю); между `send` и
публикацией `Sent` остаётся узкое окно double-send, закрытое `SETNX`-гардом.

Реализуется в два этапа: приём (Gmail History API → очистка → `gmail_inbound_raw`
→ `MessageProcessingService`) и отправка (welcome, ответы цепочкой, интеграционные
события, consumer-группы `email_core`/`email_outbound`).

## Отвергнутые альтернативы

Polling `is:unread` с пометкой прочитанным (ярлык как очередь — хрупко: человек
открыл письмо в вебе → пропуск); отдельный bounded context со своей БД (лишняя
инфраструктура); интеграционные события через доменный outbox (домен узнал бы про
email); IMAP/SMTP (теряется `gmail_thread_id` из ответа на отправку).
