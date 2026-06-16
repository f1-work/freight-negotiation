"""Две оси состояния оффера (ADR-0018): `lifecycle` + проекция `last_verdict`."""

from __future__ import annotations

from domain.aggregates import OfferContext
from domain.events import OfferLastVerdictChanged, OfferLifecycleChanged
from domain.services import create_offer
from domain.value_objects import AnalysisVerdict, OfferLifecycle
from tests._builders import make_offer_kwargs


def _offer() -> OfferContext:
    offer, _thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    offer.pull_events()
    return offer


def test_new_offer_is_active_without_verdict() -> None:
    offer = _offer()
    assert offer.lifecycle is OfferLifecycle.ACTIVE
    assert offer.last_verdict is None


def test_working_verdict_updates_projection_only() -> None:
    offer = _offer()
    offer.apply_verdict(AnalysisVerdict.PRICE_NEGOTIATION)

    assert offer.last_verdict is AnalysisVerdict.PRICE_NEGOTIATION
    assert offer.lifecycle is OfferLifecycle.ACTIVE  # рабочий вердикт не завершает
    events = offer.pull_events()
    assert [type(e) for e in events] == [OfferLastVerdictChanged]
    first = events[0]
    assert isinstance(first, OfferLastVerdictChanged) and first.old_verdict is None


def test_terminal_verdict_finishes_lifecycle() -> None:
    offer = _offer()
    offer.apply_verdict(AnalysisVerdict.ACCEPTED)

    assert offer.lifecycle is OfferLifecycle.ACCEPTED
    assert [type(e) for e in offer.pull_events()] == [
        OfferLastVerdictChanged,
        OfferLifecycleChanged,
    ]


def test_late_verdict_does_not_override_manager_lifecycle() -> None:
    offer = _offer()
    offer.decline()  # вердикт менеджера (❌)
    offer.pull_events()

    offer.apply_verdict(AnalysisVerdict.ACCEPTED)  # опоздавший анализ

    assert offer.lifecycle is OfferLifecycle.DECLINED  # вердикт менеджера цел
    assert offer.last_verdict is AnalysisVerdict.ACCEPTED  # проекция честная
    assert [type(e) for e in offer.pull_events()] == [OfferLastVerdictChanged]


def test_manager_command_overrides_terminal() -> None:
    offer = _offer()
    offer.apply_verdict(AnalysisVerdict.DECLINED)  # например, ошибка LLM
    offer.pull_events()

    offer.accept()  # менеджер переигрывает
    assert offer.lifecycle is OfferLifecycle.ACCEPTED


def test_repeat_verdict_and_command_are_noop_without_events() -> None:
    offer = _offer()
    offer.apply_verdict(AnalysisVerdict.ACCEPTED)
    offer.pull_events()

    offer.apply_verdict(AnalysisVerdict.ACCEPTED)  # передоставка анализа
    offer.accept()  # дабл-тап ✅ поверх того же lifecycle
    assert offer.pull_events() == []


def test_irrelevant_is_not_terminal() -> None:
    # IRRELEVANT больше не хоронит оффер сам (ADR-0018) — гасится авто-Hold'ом.
    offer = _offer()
    offer.apply_verdict(AnalysisVerdict.IRRELEVANT)
    assert offer.lifecycle is OfferLifecycle.ACTIVE
    assert offer.last_verdict is AnalysisVerdict.IRRELEVANT


def test_lifecycle_target_consistent_with_is_terminal() -> None:
    for verdict in AnalysisVerdict:
        assert verdict.is_terminal == (verdict.lifecycle_target is not None)
        target = verdict.lifecycle_target
        if target is not None:
            assert target.is_terminal
