"""Правило темы исходящего: «нет INBOUND ⇔ это welcome» (без Re:), иначе ровно один Re:.

Композиция, которую применяет `EmailCoreHandlers.on_message_added`:
`welcome_subject` даёт стабильную базу, `Thread.last_inbound()` решает,
welcome это или ответ, `reply_subject` добавляет ровно один ``Re:``.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.email.reply import reply_subject
from app.email.welcome import welcome_subject
from domain.aggregates import OfferContext, Thread
from domain.entities import Message
from domain.value_objects import (
    ExternalMessageRef,
    MessageDirection,
    MessageId,
    MessageSource,
    ThreadId,
)
from tests._builders import make_offer_kwargs

SUBJECT_STATIC = "Ваш грузовой оффер на TimoCom"


def _subject_for(thread: Thread, offer: OfferContext) -> str:
    # Правило core.on_message_added: до первого исходящего входящие не могут
    # заматчиться в тред, поэтому «нет INBOUND ⇔ это welcome».
    base = welcome_subject(offer, static=SUBJECT_STATIC)
    return reply_subject(base) if thread.last_inbound() is not None else base


def _offer_and_thread() -> tuple[OfferContext, Thread]:
    offer = OfferContext.create(**make_offer_kwargs())
    thread = Thread.create(thread_id=ThreadId.generate(), offer_id=offer.id)
    return offer, thread


def _inbound(text: str, ext_id: str) -> Message:
    return Message(
        id=MessageId.generate(),
        text=text,
        created_at=datetime.now(tz=UTC),
        direction=MessageDirection.INBOUND,
        external_ref=ExternalMessageRef(MessageSource.EMAIL, ext_id),
    )


def test_no_inbound_means_welcome_without_re() -> None:
    offer, thread = _offer_and_thread()
    # Welcome-сообщение уже заведено — INBOUND от этого не появляется.
    thread.add_message(
        Message.create_outbound(
            message_id=MessageId.generate(),
            text="Здравствуйте!",
            created_at=datetime.now(tz=UTC),
        )
    )

    subject = _subject_for(thread, offer)

    assert subject == f"[TC-0001] {SUBJECT_STATIC}"
    assert not subject.startswith("Re:")


def test_with_inbound_exactly_one_re() -> None:
    offer, thread = _offer_and_thread()
    thread.add_message(_inbound("Сколько за рейс?", "gmail-in-1"))

    subject = _subject_for(thread, offer)

    assert subject == f"Re: [TC-0001] {SUBJECT_STATIC}"
    # Повторное применение правила к уже готовой теме не наращивает хвост.
    assert reply_subject(subject) == subject
    assert subject.count("Re:") == 1
