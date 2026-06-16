"""Фейки Gmail для тестов: отправка и чтение без сети."""

from __future__ import annotations

import base64
from typing import Any

from app.email.gmail.reader import StaleHistoryError
from app.email.gmail.sender import SentMessage


class FakeGmailSender:
    """Дублирует интерфейс `GmailSender.send`.

    `fail_times` — сколько первых попыток упадут (для теста ретраев);
    `fail_forever` — всегда падать (для теста терминального Failed).
    """

    def __init__(
        self,
        *,
        gmail_thread_id: str = "gmail-thread-1",
        gmail_message_id: str = "gmail-msg-1",
        message_ids: list[str] | None = None,
        fail_times: int = 0,
        fail_forever: bool = False,
    ) -> None:
        self.sent: list[dict[str, Any]] = []
        self.attempts = 0
        self._gmail_thread_id = gmail_thread_id
        self._gmail_message_id = gmail_message_id
        # Разные id на каждую успешную отправку — для теста цепочки из нескольких ответов.
        self._message_ids = message_ids
        self._fail_times = fail_times
        self._fail_forever = fail_forever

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
        self.attempts += 1
        if self._fail_forever or self.attempts <= self._fail_times:
            raise RuntimeError("gmail 503 (fake)")
        self.sent.append(
            {
                "to_email": to_email,
                "subject": subject,
                "body": body,
                "gmail_thread_id": gmail_thread_id,
                "in_reply_to": in_reply_to,
                "references": references,
            }
        )
        if self._message_ids is not None:
            message_id = self._message_ids[len(self.sent) - 1]
        else:
            message_id = self._gmail_message_id
        return SentMessage(
            gmail_thread_id=self._gmail_thread_id,
            gmail_message_id=message_id,
        )


def make_gmail_payload(
    *,
    message_id: str,
    thread_id: str,
    body: str,
    from_email: str = "hans@example.com",
    to_email: str = "ops@timocom.com",
    subject: str = "Re: оффер",
    internal_date_ms: str = "1750000000000",
) -> dict[str, Any]:
    data = base64.urlsafe_b64encode(body.encode("utf-8")).decode("utf-8")
    return {
        "id": message_id,
        "threadId": thread_id,
        "internalDate": internal_date_ms,
        "payload": {
            "mimeType": "text/plain",
            "headers": [
                {"name": "From", "value": from_email},
                {"name": "To", "value": to_email},
                {"name": "Subject", "value": subject},
                {"name": "Message-Id", "value": f"<{message_id}@x>"},
            ],
            "body": {"data": data},
        },
    }


class FakeGmailReader:
    """Дублирует интерфейс `GmailReader`, отдаёт заранее заданные письма."""

    def __init__(
        self,
        messages: dict[str, dict[str, Any]],
        *,
        history_id: str = "2000",
        added_ids: list[str] | None = None,
        stale: bool = False,
    ) -> None:
        self._messages = messages
        self.history_id = history_id
        self._added_ids = added_ids if added_ids is not None else list(messages)
        self._stale = stale

    async def get_message(self, gmail_message_id: str) -> dict[str, Any]:
        return self._messages[gmail_message_id]

    async def current_history_id(self) -> str:
        return self.history_id

    async def list_added_message_ids(self, start_history_id: str) -> tuple[list[str], str]:
        if self._stale:
            raise StaleHistoryError("fake stale historyId")
        return list(self._added_ids), self.history_id

    async def list_recent_message_ids(self, max_results: int = 100) -> list[str]:
        return list(self._messages)
