"""Реестр handler'ов группы `negotiation` (диспетч по `event_type`).

`MessageAddedToThread` → LLM-анализ входящего + (по политике) авто-ответ;
`NegotiationAnalysisAdded` → применение вердикта к офферу (`last_verdict` +
lifecycle, ADR-0014/0018).
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.negotiation.analyze import AnalyzeIncomingUseCase
from app.negotiation.verdict import OfferVerdictApplier
from app.platform.config import Settings
from app.platform.events.consumer import EventHandler
from domain.ports import NegotiationAnalyzer


def build_negotiation_handlers(
    session_factory: async_sessionmaker[AsyncSession],
    analyzer: NegotiationAnalyzer,
    settings: Settings,
) -> dict[str, EventHandler]:
    return {
        "MessageAddedToThread": AnalyzeIncomingUseCase(session_factory, analyzer, settings),
        "NegotiationAnalysisAdded": OfferVerdictApplier(session_factory),
    }
