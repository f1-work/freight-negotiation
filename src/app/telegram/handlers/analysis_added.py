"""Handler `NegotiationAnalysisAdded` — компактная сводка анализа в System-топик.

Бот `system` (parse_mode=HTML) шлёт в выделенный топик: новый статус + краткое
резюме ситуации. Тело ответного письма НЕ выводим — оно видно в топике оффера
через зеркало сообщений. Для `unclear`/уверенности ниже порога добавляем пометку
«нужен человек».

Если `telegram_system_topic_id` не задан (=0) — мягкий skip с предупреждением.
"""

from __future__ import annotations

import html

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.platform.db.engine import session_scope
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from app.telegram.protocols import BotClient
from domain.entities import NegotiationAnalysis
from domain.events import DomainEvent, NegotiationAnalysisAdded
from domain.value_objects import AnalysisVerdict


class SystemAnalysisPoster:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        bot: BotClient,
        *,
        topic_id: int,
        confidence_threshold: float,
    ) -> None:
        self._session_factory = session_factory
        self._bot = bot
        self._topic_id = topic_id
        self._threshold = confidence_threshold
        self._log = structlog.get_logger(__name__)

    async def __call__(self, event: DomainEvent) -> None:
        if not isinstance(event, NegotiationAnalysisAdded):
            return
        if self._topic_id == 0:
            self._log.warning("negotiation.system.topic_not_configured")
            return

        async with session_scope(self._session_factory) as session:
            thread = await SqlAlchemyThreadRepository(session).get(event.thread_id)
            if thread is None:
                self._log.info("negotiation.system.thread_missing", thread_id=str(event.thread_id))
                return
            analysis = thread.get_analysis_by_id(event.analysis_id)
            if analysis is None:
                self._log.info(
                    "negotiation.system.analysis_missing",
                    analysis_id=str(event.analysis_id),
                )
                return

        await self._bot.send_message(self._topic_id, self._format(analysis))

    def _format(self, analysis: NegotiationAnalysis) -> str:
        status = html.escape(analysis.status.value)
        summary = html.escape(analysis.summary or "—")
        lines = [f"<b>{status}</b>", summary]
        if analysis.status == AnalysisVerdict.UNCLEAR or analysis.confidence < self._threshold:
            lines.append("⚠️ нужен человек")
        return "\n".join(lines)
