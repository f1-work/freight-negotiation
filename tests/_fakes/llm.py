"""Fake-реализация доменного порта `NegotiationAnalyzer` для тестов.

Реальный OpenAI в тестах не вызываем. Fake возвращает заранее заданный результат,
привязывая `message_id` к последнему INBOUND-сообщению треда — как делает боевой
адаптер. Счётчик `calls` помогает проверять идемпотентность (один вызов на письмо).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from domain.aggregates import OfferContext, Thread
from domain.entities import NegotiationAnalysis
from domain.ports import NegotiationAnalyzer
from domain.value_objects import (
    AnalysisVerdict,
    NegotiationAnalysisId,
    NegotiationPrice,
)


@dataclass
class FakeNegotiationAnalyzer(NegotiationAnalyzer):
    status: AnalysisVerdict
    suggested_reply: str = ""
    confidence: float = 0.9
    summary: str = "Краткая ситуация по офферу"
    calls: int = field(default=0)

    async def analyze(
        self,
        thread: Thread,
        offer: OfferContext,
        current_date: date,
    ) -> NegotiationAnalysis:
        self.calls += 1
        target = thread.last_inbound()
        assert target is not None, "analyze вызван без INBOUND-сообщения"
        return NegotiationAnalysis(
            id=NegotiationAnalysisId.generate(),
            message_id=target.id,
            status=self.status,
            clean_reply="",
            summary=self.summary,
            customer_intent="",
            price=NegotiationPrice(),
            requested_info=[],
            important_facts=[],
            suggested_reply=self.suggested_reply,
            confidence=self.confidence,
            created_at=datetime.now(tz=UTC),
        )
