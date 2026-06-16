"""Нормализация темы письма-ответа: ровно один префикс ``Re:``."""

from __future__ import annotations

from app.email.reply import reply_subject


def test_adds_single_re_to_base() -> None:
    assert reply_subject("[42] Оффер") == "Re: [42] Оффер"


def test_does_not_stack_existing_re() -> None:
    assert reply_subject("Re: [42] Оффер") == "Re: [42] Оффер"


def test_collapses_multiple_prefixes() -> None:
    assert reply_subject("RE: Re: [42] Оффер") == "Re: [42] Оффер"


def test_collapses_numbered_prefix() -> None:
    assert reply_subject("Re[2]: [42] Оффер") == "Re: [42] Оффер"


def test_trims_whitespace() -> None:
    assert reply_subject("  [42] Оффер  ") == "Re: [42] Оффер"
