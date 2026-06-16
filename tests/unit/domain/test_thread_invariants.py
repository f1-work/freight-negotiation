"""Инварианты агрегата `Thread`: дедуп сообщений, привязка анализа, write-once ссылки.

Агрегат — граница согласованности: эти правила раньше держали только app-слой и
констрейнты БД, теперь их стережёт сам корень. Передоставки/гонки в норме гасятся
гардами app-слоя ДО команд агрегата — доменные исключения здесь бэкстоп.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from domain.aggregates import Thread
from domain.entities import Message, NegotiationAnalysis
from domain.exceptions import (
    DomainValidationError,
    DuplicateAnalysisError,
    DuplicateMessageError,
    MessageNotFoundError,
)
from domain.value_objects import (
    AnalysisVerdict,
    ExternalMessageRef,
    MessageDirection,
    MessageId,
    MessageSource,
    NegotiationAnalysisId,
    NegotiationPrice,
    OfferId,
    ThreadId,
)


def _thread() -> Thread:
    return Thread.create(ThreadId.generate(), OfferId.generate())


def _inbound(ext_id: str, message_id: MessageId | None = None) -> Message:
    return Message(
        id=message_id or MessageId.generate(),
        text="входящее",
        created_at=datetime(2026, 6, 10, 10, tzinfo=UTC),
        direction=MessageDirection.INBOUND,
        external_ref=ExternalMessageRef(MessageSource.EMAIL, ext_id),
    )


def _outbound() -> Message:
    return Message.create_outbound(
        MessageId.generate(), "исходящее", datetime(2026, 6, 10, 11, tzinfo=UTC)
    )


def _analysis(message_id: MessageId) -> NegotiationAnalysis:
    return NegotiationAnalysis(
        id=NegotiationAnalysisId.generate(),
        message_id=message_id,
        status=AnalysisVerdict.PRICE_NEGOTIATION,
        clean_reply="",
        summary="",
        customer_intent="",
        price=NegotiationPrice(),
        requested_info=[],
        important_facts=[],
        suggested_reply="черновик",
        confidence=0.9,
        created_at=datetime(2026, 6, 10, 10, 5, tzinfo=UTC),
    )


# --- add_message ------------------------------------------------------------


def test_add_message_rejects_duplicate_id() -> None:
    thread = _thread()
    message = _inbound("ext-1")
    thread.add_message(message)
    with pytest.raises(DuplicateMessageError):
        thread.add_message(message)


def test_add_message_rejects_duplicate_external_ref() -> None:
    thread = _thread()
    thread.add_message(_inbound("ext-1"))
    with pytest.raises(DuplicateMessageError):
        thread.add_message(_inbound("ext-1", MessageId.generate()))


def test_add_message_rejects_inbound_without_ref() -> None:
    thread = _thread()
    inbound_without_ref = Message(
        id=MessageId.generate(),
        text="входящее без ссылки",
        created_at=datetime(2026, 6, 10, 10, tzinfo=UTC),
        direction=MessageDirection.INBOUND,
        external_ref=None,
    )
    with pytest.raises(DomainValidationError):
        thread.add_message(inbound_without_ref)


def test_add_message_allows_outbound_without_ref() -> None:
    # Исходящее без ссылки легально: external_ref появится после отправки.
    thread = _thread()
    thread.add_message(_outbound())
    assert len(thread.messages) == 1


# --- add_analysis -----------------------------------------------------------


def test_add_analysis_rejects_unknown_message() -> None:
    thread = _thread()
    with pytest.raises(MessageNotFoundError):
        thread.add_analysis(_analysis(MessageId.generate()))


def test_add_analysis_rejects_outbound_message() -> None:
    thread = _thread()
    outbound = _outbound()
    thread.add_message(outbound)
    with pytest.raises(DomainValidationError):
        thread.add_analysis(_analysis(outbound.id))


def test_add_analysis_rejects_second_analysis_for_same_message() -> None:
    thread = _thread()
    inbound = _inbound("ext-1")
    thread.add_message(inbound)
    thread.add_analysis(_analysis(inbound.id))
    with pytest.raises(DuplicateAnalysisError):
        thread.add_analysis(_analysis(inbound.id))


# --- attach_external_ref ----------------------------------------------------


def test_attach_external_ref_is_idempotent_for_same_ref() -> None:
    thread = _thread()
    outbound = _outbound()
    thread.add_message(outbound)
    ref = ExternalMessageRef(MessageSource.EMAIL, "gmail-out-1")
    thread.attach_external_ref(outbound.id, ref)
    thread.attach_external_ref(outbound.id, ref)  # повтор — no-op
    assert outbound.external_ref == ref


def test_attach_external_ref_rejects_replacement() -> None:
    # Write-once: на стабильности ссылки держится дедуп (has_external_message).
    thread = _thread()
    outbound = _outbound()
    thread.add_message(outbound)
    thread.attach_external_ref(outbound.id, ExternalMessageRef(MessageSource.EMAIL, "gmail-1"))
    with pytest.raises(DomainValidationError):
        thread.attach_external_ref(outbound.id, ExternalMessageRef(MessageSource.EMAIL, "gmail-2"))


def test_attach_external_ref_rejects_ref_of_another_message() -> None:
    thread = _thread()
    inbound = _inbound("ext-busy")
    outbound = _outbound()
    thread.add_message(inbound)
    thread.add_message(outbound)
    with pytest.raises(DuplicateMessageError):
        thread.attach_external_ref(outbound.id, ExternalMessageRef(MessageSource.EMAIL, "ext-busy"))
