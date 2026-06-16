"""Roundtrip payload интеграционных событий OutboundMessage*."""

from __future__ import annotations

import pytest

from app.email.events import (
    OutboundMessageFailed,
    OutboundMessageRequested,
    OutboundMessageSent,
)


def test_requested_roundtrip() -> None:
    event = OutboundMessageRequested(
        thread_id="11111111-1111-1111-1111-111111111111",
        message_id="22222222-2222-2222-2222-222222222222",
        to_email="hans@example.com",
        subject="[TC-1] Привет",
        body="Здравствуйте!",
        in_reply_to="<a@x>",
        references="<b@x>",
        occurred_at="2026-06-03T10:00:00+00:00",
    )
    payload = event.to_payload()
    assert "kind" not in payload
    assert OutboundMessageRequested.from_payload(payload) == event


def test_requested_message_id_required() -> None:
    payload = OutboundMessageRequested(
        thread_id="t",
        message_id="m",
        to_email="a@b.c",
        subject="s",
        body="b",
        occurred_at="2026-06-03T10:00:00+00:00",
    ).to_payload()
    del payload["message_id"]
    with pytest.raises(KeyError):
        OutboundMessageRequested.from_payload(payload)


def test_sent_roundtrip() -> None:
    event = OutboundMessageSent(
        thread_id="t",
        message_id="m",
        external_thread_id="gmail-thread",
        external_message_id="gmail-msg",
        sent_at="2026-06-03T10:00:00+00:00",
        occurred_at="2026-06-03T10:00:01+00:00",
    )
    payload = event.to_payload()
    assert "kind" not in payload
    assert OutboundMessageSent.from_payload(payload) == event


def test_sent_message_id_required() -> None:
    payload = OutboundMessageSent(
        thread_id="t",
        message_id="m",
        external_thread_id="gt",
        external_message_id="gm",
        sent_at="2026-06-03T10:00:00+00:00",
    ).to_payload()
    del payload["message_id"]
    with pytest.raises(KeyError):
        OutboundMessageSent.from_payload(payload)


def test_failed_roundtrip() -> None:
    event = OutboundMessageFailed(
        thread_id="t",
        message_id="m",
        reason="gmail 503",
        occurred_at="2026-06-03T10:00:00+00:00",
    )
    payload = event.to_payload()
    assert "kind" not in payload
    assert OutboundMessageFailed.from_payload(payload) == event
