"""Приём входящего письма → доменный `MessageProcessingService`.

Один публичный метод `process(gmail_message_id)`: тянет письмо, чистит
(`GmailMapper`), строит доменный `IncomingMessage` и скармливает
`MessageProcessingService` — мимо домена в `Thread` ничего не пишется. Параллельно
сохраняет raw+cleaned в `GmailRawStore`. Дедуп и «входящее НИКОГДА не создаёт
Thread» обеспечивает домен (ADR-0011).
"""

from __future__ import annotations

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.email.cleaning import apply_backstop, strip_known_quotes
from app.email.gmail.mapper import GmailMapper
from app.email.gmail.reader import GmailReader
from app.email.raw_store import GmailRawStore
from app.platform.db.engine import session_scope
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from domain.entities import IncomingMessage
from domain.services import MessageProcessingService
from domain.value_objects import MessageSource, ProcessingResult


class InboundProcessor:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        reader: GmailReader,
        mapper: GmailMapper,
        *,
        our_email: str = "",
    ) -> None:
        self._session_factory = session_factory
        self._reader = reader
        self._mapper = mapper
        self._our_email = our_email
        self._log = structlog.get_logger(__name__)

    async def process(self, gmail_message_id: str) -> ProcessingResult:
        payload = await self._reader.get_message(gmail_message_id)

        # Гард self-ingest: наша же исходящая почта не идёт в очистку/raw/домен.
        # Читаем заголовок `From` дёшево, ДО разбора тела (чистка по нашей почте не нужна).
        sender = self._mapper.from_email(payload)
        if sender and self._our_email and sender.casefold() == self._our_email.casefold():
            self._log.info(
                "email.inbound.skip_self", message_id=gmail_message_id, from_email=sender
            )
            return ProcessingResult.SKIPPED_SELF

        parsed = self._mapper.parse(payload)

        async with session_scope(self._session_factory) as session:
            repo = SqlAlchemyThreadRepository(session)

            # Stage 2 (канал-нейтрально): вычесть известное прошлое треда ДО добавления
            # нового сообщения (новое в prior_texts не попадает).
            prior_texts: list[str] = []
            if parsed.gmail_thread_id:
                existing = await repo.find_by_external_thread_id(parsed.gmail_thread_id)
                if existing is not None:
                    prior_texts = [m.text for m in existing.messages if m.text]
            refined = strip_known_quotes(parsed.cleaned_text, prior_texts)
            final_text = apply_backstop(refined, parsed.cleaned_text)

            incoming = IncomingMessage(
                source=MessageSource.EMAIL,
                external_message_id=parsed.gmail_message_id,
                external_thread_id=parsed.gmail_thread_id or None,
                text=final_text or None,
                sent_at=parsed.sent_at,
            )
            completed = await MessageProcessingService(repo).process(incoming)
            # raw+cleaned сохраняем всегда (для replay), в той же транзакции.
            # cleaned_text = финальный (Stage-2) текст; raw_payload неизменяем.
            await GmailRawStore(session).save(
                external_message_id=parsed.gmail_message_id,
                gmail_thread_id=parsed.gmail_thread_id,
                raw_payload=parsed.raw_payload,
                cleaned_text=final_text,
                message_id_header=parsed.message_id_header,
            )

        self._log.info(
            "email.inbound.result",
            message_id=parsed.gmail_message_id,
            thread=parsed.gmail_thread_id,
            result=completed.result.value,
        )
        return completed.result
