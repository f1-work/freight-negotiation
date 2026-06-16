"""Реестр handler'ов зеркала для consumer'а (диспетч по `event_type`).

Зеркало (send-only): `ThreadCreated` → топик + карточка; `MessageAddedToThread`
→ зеркало сообщения нужным ботом; `NegotiationAnalysisAdded` → сводка анализа в
System-топик. Реакции на смену состояния оффера (карточка/кнопки) и приём
нажатий добавляются со стороны управления. `OutboundMessageFailed` (raw,
интеграционное событие email) подключается в воркере отдельно.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.platform.config import Settings
from app.platform.events.consumer import EventHandler
from app.telegram.clients import MirrorBots
from app.telegram.handlers.analysis_added import SystemAnalysisPoster
from app.telegram.handlers.message_added import MessageAddedHandler
from app.telegram.handlers.thread_created import ThreadCreatedHandler


def build_handlers(
    session_factory: async_sessionmaker[AsyncSession],
    bots: MirrorBots,
    settings: Settings,
) -> dict[str, EventHandler]:
    return {
        "ThreadCreated": ThreadCreatedHandler(
            session_factory,
            bots.system,
            settings.telegram_chat_id,
            system_topic_id=settings.telegram_system_topic_id,
        ),
        "MessageAddedToThread": MessageAddedHandler(
            session_factory,
            customer_bot=bots.customer,
            manager_bot=bots.manager,
            chat_id=settings.telegram_chat_id,
        ),
        "NegotiationAnalysisAdded": SystemAnalysisPoster(
            session_factory,
            bots.system,
            topic_id=settings.telegram_system_topic_id,
            confidence_threshold=settings.negotiation_confidence_threshold,
        ),
    }
