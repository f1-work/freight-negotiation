"""Фейки Gmail для тестов приёма: чтение без сети."""

from __future__ import annotations

import base64
from typing import Any

from app.email.gmail.reader import StaleHistoryError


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
