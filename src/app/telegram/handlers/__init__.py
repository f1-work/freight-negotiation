"""Реестр handler'ов зеркала+управления для consumer'а (диспетч по `event_type`).

Зеркало: `ThreadCreated` → топик + карточка с рядом кнопок; `MessageAddedToThread`
→ зеркало сообщения нужным ботом; `NegotiationAnalysisAdded` → сводка анализа в
System-топик. Реакции на смену состояния оффера (ADR-0015): `OfferLifecycleChanged`,
`OfferLastVerdictChanged`, `OfferOurPriceChanged`, `OfferContextHoldChanged` —
правка заголовка/карточки/кнопок + строка в System-топик. Приём нажатий ряда
карточки — `OfferControls.on_callback` (вне реестра, на polling). `OutboundMessageFailed`
(raw, интеграционное событие email) подключается в воркере отдельно.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.platform.config import Settings
from app.platform.events.consumer import EventHandler
from app.telegram.clients import MirrorBots
from app.telegram.handlers.analysis_added import SystemAnalysisPoster
from app.telegram.handlers.hold_changed import HoldChangedHandler
from app.telegram.handlers.lifecycle_changed import OfferLifecycleChangedHandler
from app.telegram.handlers.message_added import MessageAddedHandler
from app.telegram.handlers.our_price_changed import OurPriceChangedHandler
from app.telegram.handlers.thread_created import ThreadCreatedHandler
from app.telegram.handlers.verdict_changed import OfferLastVerdictChangedHandler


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
        "OfferLifecycleChanged": OfferLifecycleChangedHandler(
            session_factory,
            bots.system,
            chat_id=settings.telegram_chat_id,
            topic_id=settings.telegram_system_topic_id,
        ),
        "OfferLastVerdictChanged": OfferLastVerdictChangedHandler(
            session_factory,
            bots.system,
            chat_id=settings.telegram_chat_id,
            topic_id=settings.telegram_system_topic_id,
        ),
        "OfferOurPriceChanged": OurPriceChangedHandler(
            session_factory,
            bots.system,
            chat_id=settings.telegram_chat_id,
            topic_id=settings.telegram_system_topic_id,
        ),
        "OfferContextHoldChanged": HoldChangedHandler(
            session_factory,
            bots.system,
            chat_id=settings.telegram_chat_id,
            topic_id=settings.telegram_system_topic_id,
        ),
    }
