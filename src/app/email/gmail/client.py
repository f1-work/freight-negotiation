"""`GmailClient` — авторизация и низкоуровневый доступ к Gmail API.

OAuth refresh-token берётся из `Settings` (secret-store/env), не из файла на диске.
`google-api-python-client` синхронный, поэтому каждый сетевой вызов оборачивается в
`asyncio.to_thread` — чтобы не блокировать event-loop воркера.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

if TYPE_CHECKING:
    from app.platform.config import Settings

# Достаточно для send + history/get + modify. modify оставляем на будущее.
GMAIL_SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]


class GmailClient:
    """Тонкая обёртка над `googleapiclient` Resource с async-исполнением."""

    def __init__(self, service: Any, *, user_id: str = "me") -> None:
        self.service = service
        self.user_id = user_id

    @classmethod
    def from_settings(cls, settings: Settings) -> GmailClient:
        credentials = Credentials(  # type: ignore[no-untyped-call]
            token=None,
            refresh_token=settings.gmail_oauth_refresh_token,
            client_id=settings.gmail_oauth_client_id,
            client_secret=settings.gmail_oauth_client_secret,
            token_uri=settings.gmail_token_uri,
            scopes=GMAIL_SCOPES,
        )
        service = build("gmail", "v1", credentials=credentials, cache_discovery=False)
        return cls(service, user_id=settings.gmail_user_id)

    async def execute(self, request: Any) -> dict[str, Any]:
        """Выполняет уже построенный запрос Gmail API в отдельном потоке."""
        return await asyncio.to_thread(request.execute)

    async def aclose(self) -> None:
        await asyncio.to_thread(self.service.close)
