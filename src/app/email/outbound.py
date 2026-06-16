"""Роль `email_outbound` — Gmail-отправка по `OutboundMessageRequested`.

Группа `email_outbound` поверх стрима `domain_events`. На запрос:
  1. `SET NX EX outbound:sent:{message_id}` — идемпотентный гард против
     повторной отправки при передоставке (одна отправка на доменное
     сообщение);
  2. отправка через `GmailSender` с ретраями/backoff;
  3. успех → `OutboundMessageSent`; исчерпали попытки → снятие гарда +
     `OutboundMessageFailed`.

В БД ядра НЕ пишет — чистый транспорт. Результат уходит событием; применение к
`Thread` — на стороне роли `email_core`.
"""

from __future__ import annotations

import asyncio
from typing import Any

import structlog
from redis.asyncio import Redis

from app.email.events import (
    EVT_OUTBOUND_FAILED,
    EVT_OUTBOUND_SENT,
    OutboundMessageFailed,
    OutboundMessageRequested,
    OutboundMessageSent,
    publish_email_event,
)
from app.email.gmail.sender import GmailSender, SentMessage
from app.platform.config import Settings
from app.platform.events.consumer import RawHandler


class OutboundHandler:
    def __init__(
        self,
        redis: Redis,
        sender: GmailSender,
        settings: Settings,
        *,
        base_backoff: float = 1.0,
    ) -> None:
        self._redis = redis
        self._sender = sender
        self._stream = settings.event_stream
        self._max_attempts = settings.gmail_send_max_attempts
        self._base_backoff = base_backoff
        self._log = structlog.get_logger(__name__)

    def registry(self) -> dict[str, RawHandler]:
        return {"OutboundMessageRequested": self.on_requested}

    async def on_requested(self, payload: dict[str, Any]) -> None:
        req = OutboundMessageRequested.from_payload(payload)

        # Резерв ставится ДО отправки — передоставка запроса (или повторное
        # OUTBOUND-событие) не приведёт к повторному письму: одна отправка на
        # доменное сообщение. Резерв с TTL: краш в момент отправки
        # самовосстановится (ключ протухнет → повтор переотправит). Дубля
        # штатно нет — durable-гард по external_ref ловит уже отправленное
        # раньше, чем TTL истечёт.
        guard_key = _guard_key(req)
        if not await self._redis.set(guard_key, "1", nx=True, ex=_OUTBOUND_GUARD_TTL_SECONDS):
            return

        try:
            sent = await self._send_with_retries(req)
        except Exception as exc:
            # Снимаем резерв, чтобы сообщение можно было отправить повторно.
            await self._redis.delete(guard_key)
            self._log.error("email.outbound.exhausted", thread_id=req.thread_id, error=str(exc))
            failed = OutboundMessageFailed(
                thread_id=req.thread_id, message_id=req.message_id, reason=str(exc)
            )
            await publish_email_event(
                self._redis, self._stream, EVT_OUTBOUND_FAILED, failed.to_payload()
            )
            return

        result = OutboundMessageSent(
            thread_id=req.thread_id,
            message_id=req.message_id,
            external_thread_id=sent.gmail_thread_id,
            external_message_id=sent.gmail_message_id,
            sent_at=req.occurred_at or "",
        )
        await publish_email_event(self._redis, self._stream, EVT_OUTBOUND_SENT, result.to_payload())

    async def _send_with_retries(self, req: OutboundMessageRequested) -> SentMessage:
        attempt = 0
        while True:
            try:
                return await self._sender.send(
                    to_email=req.to_email,
                    subject=req.subject,
                    body=req.body,
                    gmail_thread_id=req.external_thread_id,
                    in_reply_to=req.in_reply_to,
                    references=req.references,
                )
            except Exception as exc:
                attempt += 1
                if attempt >= self._max_attempts:
                    raise
                self._log.warning(
                    "email.outbound.retry",
                    thread_id=req.thread_id,
                    attempt=attempt,
                    error=str(exc),
                )
                await asyncio.sleep(self._base_backoff * (2 ** (attempt - 1)))


# TTL резерва отправки (сек): заметно больше времени отправки+ретраев, чтобы
# краш в момент отправки самовосстанавливался, но штатного дубля не возникало.
_OUTBOUND_GUARD_TTL_SECONDS = 600


def _guard_key(req: OutboundMessageRequested) -> str:
    """Ключ резерва идемпотентности: одна отправка на доменное сообщение."""
    return f"outbound:sent:{req.message_id}"
