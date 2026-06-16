"""Реестр handler'ов группы `negotiation` (диспетч по `event_type`).

`MessageAddedToThread` → LLM-анализ входящего + (по политике) авто-ответ.
Применение вердикта к офферу (`NegotiationAnalysisAdded`) — отдельным
обработчиком, добавляется следующим шагом.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.negotiation.analyze import AnalyzeIncomingUseCase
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
    }
