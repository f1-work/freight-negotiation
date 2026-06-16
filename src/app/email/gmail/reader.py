"""`GmailReader` — инкрементальное чтение входящих через History API.

Watermark `historyId` хранится снаружи (Redis-ключ; см. воркер). Метод
`list_added_message_ids` отдаёт id новых писем с момента watermark и новый
watermark. При протухшем/неизвестном `historyId` Gmail возвращает 404 → поднимаем
`StaleHistoryError`, воркер делает full-resync через `list_recent_message_ids` +
`current_history_id`.
"""

from __future__ import annotations

from typing import Any

from googleapiclient.errors import HttpError

from app.email.gmail.client import GmailClient


class StaleHistoryError(Exception):
    """`historyId` устарел (Gmail 404) — нужен full-resync."""


class GmailReader:
    def __init__(self, client: GmailClient) -> None:
        self._client = client

    async def current_history_id(self) -> str:
        profile = await self._client.execute(
            self._client.service.users().getProfile(userId=self._client.user_id)
        )
        return str(profile.get("historyId", ""))

    async def list_added_message_ids(self, start_history_id: str) -> tuple[list[str], str]:
        """Возвращает (id добавленных писем, новый historyId) с момента watermark."""
        message_ids: list[str] = []
        latest_history_id = start_history_id
        page_token: str | None = None
        try:
            while True:
                response = await self._client.execute(
                    self._client.service.users()
                    .history()
                    .list(
                        userId=self._client.user_id,
                        startHistoryId=start_history_id,
                        historyTypes=["messageAdded"],
                        pageToken=page_token,
                    )
                )
                for record in response.get("history", []):
                    for added in record.get("messagesAdded", []):
                        message = added.get("message", {})
                        msg_id = message.get("id")
                        if msg_id:
                            message_ids.append(msg_id)
                latest_history_id = str(response.get("historyId", latest_history_id))
                page_token = response.get("nextPageToken")
                if not page_token:
                    break
        except HttpError as exc:
            if exc.resp.status == 404:
                raise StaleHistoryError(str(exc)) from exc
            raise
        # Уникализируем, сохраняя порядок (одно письмо может встретиться дважды).
        return list(dict.fromkeys(message_ids)), latest_history_id

    async def list_recent_message_ids(self, max_results: int = 100) -> list[str]:
        """Full-resync: последние письма ящика (для протухшего historyId)."""
        response = await self._client.execute(
            self._client.service.users()
            .messages()
            .list(userId=self._client.user_id, maxResults=max_results)
        )
        return [m["id"] for m in response.get("messages", []) if m.get("id")]

    async def get_message(self, gmail_message_id: str) -> dict[str, Any]:
        return await self._client.execute(
            self._client.service.users()
            .messages()
            .get(userId=self._client.user_id, id=gmail_message_id, format="full")
        )
