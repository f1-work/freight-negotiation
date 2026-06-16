"""Доменный сервис со-создания `create_offer` (чистый домен, без БД)."""

from __future__ import annotations

import pytest

from domain.events import OfferContextCreated, ThreadCreated
from domain.exceptions import ThreadAlreadyAttachedError
from domain.services import create_offer
from domain.value_objects import ThreadId
from tests._builders import make_offer_kwargs


def test_create_offer_returns_pair_one_to_one() -> None:
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]

    # Ровно один тред, связь только по offer_id (границы агрегатов).
    assert thread.offer_id == offer.id
    assert offer.thread_id == thread.id


def test_attach_second_thread_is_rejected() -> None:
    """Инвариант 1:1: повтор того же треда — no-op, другой тред — ошибка."""
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]

    offer.attach_thread(thread.id)  # повтор — no-op
    assert offer.thread_id == thread.id

    with pytest.raises(ThreadAlreadyAttachedError, match="уже связан"):
        offer.attach_thread(ThreadId.generate())


def test_create_offer_records_both_events() -> None:
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]

    offer_events = offer.pull_events()
    thread_events = thread.pull_events()

    assert any(isinstance(e, OfferContextCreated) for e in offer_events)
    assert any(isinstance(e, ThreadCreated) for e in thread_events)


def test_create_offer_pair_starts_on_hold() -> None:
    """Оффер рождается на паузе (ADR-0016); welcome это не блокирует."""
    offer, _thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]

    assert offer.on_hold is True


def test_create_offer_thread_id_is_unique_per_offer() -> None:
    offer_a, thread_a = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    offer_b, thread_b = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]

    assert offer_a.id != offer_b.id
    assert thread_a.id != thread_b.id
