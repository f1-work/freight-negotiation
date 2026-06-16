"""Корпус реальных raw-тел: нагрузка клиента не теряется, шум срезается.

Прогоняем полный конвейер очистки (Stage 1 mapper → Stage 2 strip_known_quotes →
backstop) по каждому фикстуру и проверяем `must_keep` / `must_not_appear` + непустоту.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.email.cleaning import apply_backstop, strip_known_quotes
from app.email.gmail.mapper import GmailMapper
from tests._fakes.email_fixtures import load_email_fixtures

_FIXTURES = load_email_fixtures()


def _final_text(fixture: dict[str, Any]) -> str:
    stage1 = GmailMapper().clean_incoming_body(fixture["raw_body"])
    refined = strip_known_quotes(stage1, list(fixture.get("prior_texts", [])))
    return apply_backstop(refined, stage1)


def test_corpus_is_loaded() -> None:
    assert _FIXTURES, "корпус фикстур tests/fixtures/email/*.json пуст"


@pytest.mark.parametrize("fixture", _FIXTURES, ids=lambda f: f["name"])
def test_payload_preserved_and_noise_removed(fixture: dict[str, Any]) -> None:
    final = _final_text(fixture)

    for keep in fixture.get("must_keep", []):
        assert keep in final, f"[{fixture['name']}] потеряна нагрузка клиента: {keep!r}"
    for noise in fixture.get("must_not_appear", []):
        assert noise not in final, f"[{fixture['name']}] не срезан мусор: {noise!r}"
    if fixture["raw_body"].strip():
        assert final.strip(), f"[{fixture['name']}] пустой результат при непустом исходнике"
