"""`OpenAINegotiationAnalyzer` — реализация доменного порта `NegotiationAnalyzer`.

Строит промт (`prompt.py`), зовёт OpenAI (`client.py`), парсит строгий JSON в
`NegotiationAnalysis`. При любом сбое/невалидном ответе → консервативный фолбэк
(`status=unclear`, `suggested_reply=""`, `confidence=0.0`): ответ не уйдёт,
ситуация всплывёт в логе, consumer не зациклится на «ядовитом» письме.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import structlog

from app.negotiation.llm.client import OpenAIClient
from app.negotiation.llm.prompt import build_system_prompt, build_user_prompt
from domain.aggregates import OfferContext, Thread
from domain.entities import NegotiationAnalysis
from domain.ports import NegotiationAnalyzer
from domain.value_objects import (
    AnalysisVerdict,
    Currency,
    MessageId,
    NegotiationAnalysisId,
    NegotiationPrice,
    OfferContextPrice,
)

_log = structlog.get_logger(__name__)


def _now() -> datetime:
    return datetime.now(tz=UTC)


def _fallback(message_id: MessageId, created_at: datetime) -> NegotiationAnalysis:
    return NegotiationAnalysis(
        id=NegotiationAnalysisId.generate(),
        message_id=message_id,
        status=AnalysisVerdict.UNCLEAR,
        clean_reply="",
        summary="",
        customer_intent="",
        price=NegotiationPrice(),
        requested_info=[],
        important_facts=[],
        suggested_reply="",
        confidence=0.0,
        created_at=created_at,
    )


def _parse_price_part(part: Any) -> OfferContextPrice | None:
    if not isinstance(part, dict):
        return None
    amount = part.get("amount")
    currency = part.get("currency")
    if amount in (None, "", "null") or currency is None:
        return None
    try:
        return OfferContextPrice(amount=Decimal(str(amount)), currency=Currency(currency))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _parse_price(data: Any) -> NegotiationPrice:
    if not isinstance(data, dict):
        return NegotiationPrice()
    comment = data.get("price_comment")
    return NegotiationPrice(
        original_offer_price=_parse_price_part(data.get("original_offer_price")),
        our_offered_price=_parse_price_part(data.get("our_offered_price")),
        customer_counter_price=_parse_price_part(data.get("customer_counter_price")),
        price_comment=comment if isinstance(comment, str) else None,
    )


def parse_analysis_response(
    content: str,
    *,
    message_id: MessageId,
    created_at: datetime,
) -> NegotiationAnalysis:
    """Парсит JSON-ответ LLM в `NegotiationAnalysis`; при любой проблеме — фолбэк.

    Pure-функция (без I/O) — тестируется напрямую.
    """
    try:
        data = json.loads(content)
        if not isinstance(data, dict):
            raise ValueError("ответ LLM не JSON-объект")

        # Служебные lifecycle-статусы ("new"/"closed") в AnalysisVerdict не входят —
        # конструктор поднимет ValueError, и сработает общий фолбэк.
        status = AnalysisVerdict(data["status"])

        confidence = float(data.get("confidence", 0.0))
        if not 0.0 <= confidence <= 1.0:
            confidence = 0.0

        requested = data.get("requested_info") or []
        facts = data.get("important_facts") or []

        # `suggested_reply` уходит клиенту авто-ответом — не коэрсим через str():
        # JSON-mode гарантирует только синтаксис, и не-строка (dict/list) после
        # str() стала бы валидным «черновиком» и была бы отправлена. Не строка →
        # пустой черновик (send-policy не отправит).
        raw_reply = data.get("suggested_reply")
        suggested_reply = raw_reply if isinstance(raw_reply, str) else ""

        return NegotiationAnalysis(
            id=NegotiationAnalysisId.generate(),
            message_id=message_id,
            status=status,
            clean_reply=str(data.get("clean_reply") or ""),
            summary=str(data.get("summary") or ""),
            customer_intent=str(data.get("customer_intent") or ""),
            price=_parse_price(data.get("price")),
            requested_info=[str(x) for x in requested] if isinstance(requested, list) else [],
            important_facts=[str(x) for x in facts] if isinstance(facts, list) else [],
            suggested_reply=suggested_reply,
            confidence=confidence,
            created_at=created_at,
        )
    except (json.JSONDecodeError, KeyError, ValueError, TypeError):
        _log.warning("negotiation.analyze.parse_failed", message_id=str(message_id))
        return _fallback(message_id, created_at)


class OpenAINegotiationAnalyzer(NegotiationAnalyzer):
    def __init__(self, client: OpenAIClient) -> None:
        self._client = client

    async def analyze(
        self,
        thread: Thread,
        offer: OfferContext,
        current_date: date,
    ) -> NegotiationAnalysis:
        target = thread.last_inbound()
        if target is None:
            raise ValueError(f"analyze вызван для Thread {thread.id.value} без INBOUND-сообщений")

        created_at = _now()
        system = build_system_prompt()
        user = build_user_prompt(thread, offer, current_date)

        try:
            content = await self._client.complete_json(system, user)
        except Exception:
            _log.exception("negotiation.analyze.llm_failed", thread_id=str(thread.id))
            return _fallback(target.id, created_at)

        return parse_analysis_response(content, message_id=target.id, created_at=created_at)
