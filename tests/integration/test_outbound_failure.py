"""Gmail 5xx → ретраи → терминальный OutboundMessageFailed."""

from __future__ import annotations

import json

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.email.events import OutboundMessageRequested
from app.email.outbound import OutboundHandler
from app.platform.config import Settings
from tests._fakes.gmail import FakeGmailSender


async def test_send_failure_exhausts_and_emits_failed(
    db_engine: AsyncEngine, db_session: AsyncSession, redis_client: Redis, settings: Settings
) -> None:
    sender = FakeGmailSender(fail_forever=True)
    outbound = OutboundHandler(redis_client, sender, settings, base_backoff=0)
    payload = OutboundMessageRequested(
        thread_id="22222222-2222-2222-2222-222222222222",
        message_id="33333333-3333-3333-3333-333333333333",
        to_email="hans@example.com",
        subject="[TC-2] Привет",
        body="Здравствуйте!",
    ).to_payload()

    await outbound.on_requested(payload)

    # Исчерпали ровно max_attempts попыток.
    assert sender.attempts == settings.gmail_send_max_attempts
    assert len(sender.sent) == 0

    entries = await redis_client.xrange(settings.event_stream)
    types = [fields.get("event_type") for _id, fields in entries]
    assert "OutboundMessageFailed" in types
    assert "OutboundMessageSent" not in types
    failed = next(
        json.loads(fields["payload"])
        for _id, fields in entries
        if fields.get("event_type") == "OutboundMessageFailed"
    )
    assert failed["message_id"] == "33333333-3333-3333-3333-333333333333"
