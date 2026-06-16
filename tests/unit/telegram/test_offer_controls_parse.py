"""Разбор `callback_data` + ряд кнопок управления карточкой (ADR-0015)."""

from __future__ import annotations

from app.telegram.render import (
    ACCEPT_ACTION,
    DECLINE_ACTION,
    HOLD_ACTION,
    MANUAL_ACTION,
    build_offer_controls_markup,
)
from app.telegram.updates import parse_callback_data
from domain.aggregates import OfferContext
from tests._builders import make_offer_kwargs


def _offer(*, on_hold: bool = False) -> OfferContext:
    # Доступ к _on_hold напрямую — тестовая регидрация: состояние полей
    # защищено свойствами, мимо команд его выставляет только маппер/тест.
    offer = OfferContext.create(**make_offer_kwargs())  # type: ignore[arg-type]
    offer.pull_events()
    offer._on_hold = on_hold
    return offer


def test_parse_valid() -> None:
    assert parse_callback_data("hold:abc-123") == ("hold", "abc-123")
    assert parse_callback_data("manual:xyz") == ("manual", "xyz")
    assert parse_callback_data("accept:o-1") == ("accept", "o-1")
    assert parse_callback_data("decline:o-2") == ("decline", "o-2")


def test_parse_garbage_returns_none() -> None:
    assert parse_callback_data(None) is None
    assert parse_callback_data("") is None
    assert parse_callback_data("noseparator") is None
    assert parse_callback_data("unknown:abc") is None
    assert parse_callback_data("hold:") is None
    assert parse_callback_data("accept:") is None


def test_markup_active_has_verdicts_left_of_hold() -> None:
    """Активный оффер: ряд `[✅][❌][⏸/▶][✉️]`, ✅/❌ слева от Hold (ADR-0014)."""
    offer = _offer(on_hold=False)
    row = build_offer_controls_markup(offer).inline_keyboard[0]
    assert [b.text for b in row] == ["✅", "❌", "⏸️", "✉️"]
    assert row[0].callback_data == f"{ACCEPT_ACTION}:{offer.id.value}"
    assert row[1].callback_data == f"{DECLINE_ACTION}:{offer.id.value}"
    assert row[2].callback_data == f"{HOLD_ACTION}:{offer.id.value}"
    assert row[3].callback_data == f"{MANUAL_ACTION}:{offer.id.value}"


def test_markup_held_shows_resume_icon() -> None:
    row = build_offer_controls_markup(_offer(on_hold=True)).inline_keyboard[0]
    assert row[2].text == "▶️"  # Hold-кнопка — третья (после ✅/❌)


def test_markup_manual_pending_shows_hourglass() -> None:
    row = build_offer_controls_markup(_offer(), manual_pending=True).inline_keyboard[0]
    assert row[3].text == "⏳"  # ✉️ — четвёртая


def test_markup_hides_verdicts_after_terminal() -> None:
    """После ✅/❌ кнопки вердиктов убраны — остаётся `[⏸/▶][✉️]` (стейл-гард)."""
    for finish in (OfferContext.accept, OfferContext.decline):
        offer = _offer(on_hold=True)
        finish(offer)
        row = build_offer_controls_markup(offer).inline_keyboard[0]
        assert [b.text for b in row] == ["▶️", "✉️"]
