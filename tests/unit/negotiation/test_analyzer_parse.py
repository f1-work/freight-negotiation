"""Парсинг ответа LLM: `suggested_reply` не уходит клиенту, если это не строка.

JSON-mode гарантирует только синтаксис. Не-строковый `suggested_reply` (dict/list)
после `str()` стал бы валидным «черновиком» и был бы авто-отправлен — поэтому такой
ответ нормализуется в пустую строку (send-policy его не отправит).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from app.negotiation.llm.analyzer import parse_analysis_response
from domain.value_objects import AnalysisVerdict, MessageId


def _parse(payload: dict[str, object]):
    return parse_analysis_response(
        json.dumps(payload),
        message_id=MessageId.generate(),
        created_at=datetime.now(tz=UTC),
    )


def test_string_suggested_reply_preserved() -> None:
    analysis = _parse(
        {
            "status": "price_negotiation",
            "suggested_reply": "Готовы обсудить 1150 EUR.",
            "confidence": 0.9,
        }
    )
    assert analysis.status == AnalysisVerdict.PRICE_NEGOTIATION
    assert analysis.suggested_reply == "Готовы обсудить 1150 EUR."


def test_non_string_suggested_reply_becomes_empty() -> None:
    # Активный статус + высокая уверенность: без нормализации dict ушёл бы клиенту.
    analysis = _parse(
        {
            "status": "price_negotiation",
            "suggested_reply": {"body": "Готовы обсудить"},
            "confidence": 0.95,
        }
    )
    assert analysis.status == AnalysisVerdict.PRICE_NEGOTIATION
    assert analysis.suggested_reply == ""


def test_list_suggested_reply_becomes_empty() -> None:
    analysis = _parse(
        {
            "status": "need_info",
            "suggested_reply": ["строка-один", "строка-два"],
            "confidence": 0.9,
        }
    )
    assert analysis.suggested_reply == ""
