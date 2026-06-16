"""`GmailSender` — отправка письма через Gmail API.

Получает уже готовые `subject`/`body` (рендер — в app-слое ядра; шлюз ничего
не достраивает). Возвращает `(gmail_thread_id, gmail_message_id)` из ответа
API — это и есть привязка цепочки. Поддерживает ответ в существующую цепочку
через `gmail_thread_id` + заголовки `In-Reply-To`/`References`.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from email.message import EmailMessage

from app.email.gmail.client import GmailClient


@dataclass(frozen=True)
class SentMessage:
    gmail_thread_id: str
    gmail_message_id: str


class GmailSender:
    def __init__(self, client: GmailClient, *, sender_email: str) -> None:
        self._client = client
        self._sender_email = sender_email

    async def send(
        self,
        *,
        to_email: str,
        subject: str,
        body: str,
        gmail_thread_id: str | None = None,
        in_reply_to: str | None = None,
        references: str | None = None,
    ) -> SentMessage:
        message = EmailMessage()
        message["To"] = to_email
        message["From"] = self._sender_email
        message["Subject"] = subject
        if in_reply_to:
            message["In-Reply-To"] = in_reply_to
        if references:
            message["References"] = references
        message.set_content(body)

        raw = base64.urlsafe_b64encode(message.as_bytes()).decode("utf-8")
        request_body: dict[str, str] = {"raw": raw}
        if gmail_thread_id:
            request_body["threadId"] = gmail_thread_id

        result = await self._client.execute(
            self._client.service.users()
            .messages()
            .send(userId=self._client.user_id, body=request_body)
        )
        return SentMessage(
            gmail_thread_id=result.get("threadId", ""),
            gmail_message_id=result.get("id", ""),
        )
