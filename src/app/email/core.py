"""Роль `email_core` — заведение welcome в тред и применение результата отправки.

Группа `email_core` поверх стрима `domain_events`. Welcome — это первое
OUTBOUND-сообщение треда, дальше оно едет общим конвейером исходящих:
  - `ThreadCreated`        → guard (в треде нет OUTBOUND) → welcome_body
                             → `add_message(OUTBOUND)` → save; отправку
                             инициирует fan-out `MessageAddedToThread`;
  - `MessageAddedToThread` → OUTBOUND без external_ref → publish
                             `OutboundMessageRequested`;
  - `OutboundMessageSent`  → `set_external_thread_id` + `attach_external_ref`
                             (идемпотентно);
  - `OutboundMessageFailed`→ структурный лог (тред не трогаем);
  - `ManualAnalysisRequested` → переотправка welcome, если переписка не началась
                             (нет INBOUND, OUTBOUND без external_ref): тот же
                             `message_id` — конвейер исходящих идемпотентен.

Доступ к БД ядра — через доменные операции/репозиторий; raw SQL по таблицам
ядра не пишем.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import structlog
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.email.events import (
    EVT_OUTBOUND_REQUESTED,
    OutboundMessageFailed,
    OutboundMessageRequested,
    OutboundMessageSent,
    publish_email_event,
)
from app.email.raw_store import GmailRawStore
from app.email.reply import reply_subject
from app.email.welcome import welcome_body, welcome_subject
from app.platform.config import Settings
from app.platform.db.engine import session_scope
from app.platform.events.consumer import RawHandler
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from domain.aggregates import Thread
from domain.entities import Message
from domain.value_objects import (
    ExternalMessageRef,
    MessageDirection,
    MessageId,
    MessageSource,
    OfferId,
    ThreadId,
)


class EmailCoreHandlers:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        redis: Redis,
        settings: Settings,
    ) -> None:
        self._session_factory = session_factory
        self._redis = redis
        self._settings = settings
        self._stream = settings.event_stream
        self._log = structlog.get_logger(__name__)

    def registry(self) -> dict[str, RawHandler]:
        return {
            "ThreadCreated": self.on_thread_created,
            "MessageAddedToThread": self.on_message_added,
            "OutboundMessageSent": self.on_outbound_sent,
            "OutboundMessageFailed": self.on_outbound_failed,
            # Команда ✉️ (ADR-0013). Имя события — литералом: конверт
            # самоописываемый, negotiation-контекст не импортируем.
            "ManualAnalysisRequested": self.on_manual_requested,
        }

    async def on_message_added(self, payload: dict[str, Any]) -> None:
        """OUTBOUND-сообщение в треде → запрос на отправку письма.

        Реагирует на доменное `MessageAddedToThread`. Шлёт письмо только для
        исходящих, ещё не отправленных, с текстом и с известным контактом.
        Входящие (INBOUND) — no-op.
        """
        thread_id = ThreadId.from_string(payload["thread_id"])
        message_id = MessageId.from_string(payload["message_id"])

        async with session_scope(self._session_factory) as session:
            thread = await SqlAlchemyThreadRepository(session).get(thread_id)
            if thread is None:
                self._log.info("email.reply.thread_missing", thread_id=str(thread_id))
                return
            message = thread.get_message_by_id(message_id)
            if message is None:
                self._log.info("email.reply.message_missing", message_id=str(message_id))
                return
            if message.direction != MessageDirection.OUTBOUND:
                return  # входящее письмо не инициирует
            if message.external_ref is not None:
                return  # уже отправлено (durable-гард; покрывает и welcome-сообщение)
            if not message.text:
                self._log.info("email.reply.empty_text", message_id=str(message_id))
                return

            requested = await self._build_request(session, thread, message)

        if requested is None:
            return
        await publish_email_event(
            self._redis, self._stream, EVT_OUTBOUND_REQUESTED, requested.to_payload()
        )

    async def on_manual_requested(self, payload: dict[str, Any]) -> None:
        """✉️ как «переотправить welcome» — только пока переписка не началась.

        Без отправленного welcome у треда нет `external_thread_id`, входящие
        не матчатся — переписка мертва, и анализ (negotiation-роль того же
        события) делает no-op. Гейт «нет INBOUND»: если переписка живёт,
        ✉️ — команда анализа, а не переотправки. Переотправка идёт тем же
        `message_id` — идемпотентность конвейера исходящих сохраняется.
        """
        thread_id = ThreadId.from_string(payload["thread_id"])
        async with session_scope(self._session_factory) as session:
            thread = await SqlAlchemyThreadRepository(session).get(thread_id)
            if thread is None:
                self._log.info("email.resend.thread_missing", thread_id=str(thread_id))
                return
            if thread.last_inbound() is not None:
                return
            unsent = next(
                (
                    m
                    for m in thread.messages
                    if m.direction == MessageDirection.OUTBOUND
                    and m.external_ref is None
                    and m.text
                ),
                None,
            )
            if unsent is None:
                self._log.info("email.resend.nothing_unsent", thread_id=str(thread_id))
                return

            requested = await self._build_request(session, thread, unsent)

        if requested is None:
            return
        await publish_email_event(
            self._redis, self._stream, EVT_OUTBOUND_REQUESTED, requested.to_payload()
        )
        self._log.info(
            "email.resend.requested",
            thread_id=str(thread_id),
            message_id=str(unsent.id.value),
        )

    async def _build_request(
        self,
        session: AsyncSession,
        thread: Thread,
        message: Message,
    ) -> OutboundMessageRequested | None:
        """Собирает `OutboundMessageRequested` для OUTBOUND-сообщения треда."""
        offer = await OfferContextRepository(session).get_by_id(thread.offer_id)
        if offer is None or offer.contact.email is None:
            self._log.warning("email.reply.no_contact_email", thread_id=str(thread.id))
            return None

        base = welcome_subject(offer, static=self._settings.welcome_subject)
        # До первого исходящего входящие физически не могут заматчиться в
        # тред (external_thread_id ещё None), поэтому «нет INBOUND ⇔ это
        # welcome» — welcome уходит без ``Re:``, ответы — с ним.
        subject = reply_subject(base) if thread.last_inbound() is not None else base
        # Тредим по RFC Message-ID письма кастомера (не по gmail API id!) —
        # иначе у получателя (напр. Яндекс) ответ придёт отдельным письмом.
        # gmail threadId склеивает тред только в нашем ящике.
        ref = thread.last_inbound_ref()
        reply_to_header = (
            await GmailRawStore(session).get_message_id_header(ref.external_message_id)
            if ref is not None
            else None
        )
        return OutboundMessageRequested(
            thread_id=str(thread.id),
            message_id=str(message.id),
            to_email=offer.contact.email,
            subject=subject,
            body=message.text,
            in_reply_to=reply_to_header,
            references=reply_to_header,
            external_thread_id=thread.external_thread_id,
        )

    async def on_thread_created(self, payload: dict[str, Any]) -> None:
        """ThreadCreated → заводим welcome как первое OUTBOUND-сообщение треда."""
        thread_id = ThreadId.from_string(payload["thread_id"])
        offer_id = OfferId.from_string(payload["offer_id"])

        async with session_scope(self._session_factory) as session:
            repo = SqlAlchemyThreadRepository(session)
            thread = await repo.get(thread_id)
            offer = await OfferContextRepository(session).get_by_id(offer_id)
            if thread is None or offer is None:
                # Событие опередило запись агрегатов / удалены → no-op.
                self._log.info("email.welcome.aggregate_missing", thread_id=str(thread_id))
                return
            if any(m.direction == MessageDirection.OUTBOUND for m in thread.messages):
                # Welcome уже заведён (передоставка ThreadCreated) → идемпотентный no-op.
                return
            if offer.contact.email is None:
                self._log.warning("email.welcome.no_contact_email", thread_id=str(thread_id))
                return

            thread.add_message(
                Message.create_outbound(
                    message_id=MessageId.generate(),
                    text=welcome_body(offer),
                    created_at=datetime.now(tz=UTC),
                )
            )
            await repo.save(thread)

    async def on_outbound_sent(self, payload: dict[str, Any]) -> None:
        sent = OutboundMessageSent.from_payload(payload)
        thread_id = ThreadId.from_string(sent.thread_id)
        ref = ExternalMessageRef(
            source=MessageSource.EMAIL,
            external_message_id=sent.external_message_id,
        )

        async with session_scope(self._session_factory) as session:
            repo = SqlAlchemyThreadRepository(session)
            thread = await repo.get(thread_id)
            if thread is None:
                self._log.warning("email.welcome.thread_missing_on_sent", thread_id=sent.thread_id)
                return
            if thread.has_external_message(ref):
                # Уже применено (передоставка OutboundMessageSent) → идемпотентный no-op.
                return

            if thread.external_thread_id is None:
                thread.set_external_thread_id(sent.external_thread_id)

            message_id = MessageId.from_string(sent.message_id)
            if thread.get_message_by_id(message_id) is None:
                # Аномалия (сообщение исчезло) — логируем и выходим, не зацикливая consumer.
                self._log.warning(
                    "email.outbound.message_missing_on_sent",
                    thread_id=sent.thread_id,
                    message_id=sent.message_id,
                )
                return
            thread.attach_external_ref(message_id, ref)
            await repo.save(thread)

    async def on_outbound_failed(self, payload: dict[str, Any]) -> None:
        failed = OutboundMessageFailed.from_payload(payload)
        # На этой итерации — структурный лог; канал алертов оператору — отдельной фичей.
        self._log.error(
            "email.welcome.failed",
            thread_id=failed.thread_id,
            message_id=failed.message_id,
            reason=failed.reason,
        )
