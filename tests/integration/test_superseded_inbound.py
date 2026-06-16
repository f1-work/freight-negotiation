"""Send-time re-check свежести (ADR-0013): входящее, устаревшее за окно LLM, не отвечается.

Гейт свежести в `AnalyzeIncomingUseCase` отрабатывает ДО LLM. Пока шёл LLM-вызов,
в тред приехало более свежее входящее (симуляция приёма email — другой процесс).
`_persist` перечитывает тред: анализ устаревшего письма сохраняется (знание), но
авто-ответ подавлён — иначе устаревший черновик ушёл бы реплаем на новое письмо
(email тредит OUTBOUND по последнему входящему).
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.negotiation.analyze import AnalyzeIncomingUseCase
from app.platform.config import Settings
from app.platform.db.engine import create_session_factory, session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from domain.aggregates import OfferContext, Thread
from domain.entities import Message, NegotiationAnalysis
from domain.events import MessageAddedToThread
from domain.ports import NegotiationAnalyzer
from domain.services import create_offer
from domain.value_objects import (
    AnalysisVerdict,
    ExternalMessageRef,
    MessageDirection,
    MessageId,
    MessageSource,
    ThreadId,
)
from tests._builders import activate_offer, make_offer_kwargs
from tests._fakes.llm import FakeNegotiationAnalyzer


def _inbound(text: str, ext_id: str, at: datetime) -> Message:
    return Message(
        id=MessageId.generate(),
        text=text,
        created_at=at,
        direction=MessageDirection.INBOUND,
        external_ref=ExternalMessageRef(MessageSource.EMAIL, ext_id),
    )


class AddInboundWhileAnalyzing(NegotiationAnalyzer):
    """Обёртка fake-анализатора: внутри `analyze` добавляет в тред новое входящее.

    Симулирует письмо клиента, пришедшее из приёма email в окне LLM-вызова: гейт
    свежести на триггере уже пройден, новое входящее появляется до `_persist`.
    """

    def __init__(
        self,
        inner: FakeNegotiationAnalyzer,
        session_factory: async_sessionmaker[AsyncSession],
        thread_id: ThreadId,
        newer: Message,
    ) -> None:
        self._inner = inner
        self._session_factory = session_factory
        self._thread_id = thread_id
        self._newer = newer

    async def analyze(
        self,
        thread: Thread,
        offer: OfferContext,
        current_date: date,
    ) -> NegotiationAnalysis:
        result = await self._inner.analyze(thread, offer, current_date)  # привязан к старому
        async with session_scope(self._session_factory) as session:
            repo = SqlAlchemyThreadRepository(session)
            loaded = await repo.get(self._thread_id)
            assert loaded is not None
            loaded.add_message(self._newer)
            await repo.save(loaded)
        return result


async def test_superseded_inbound_saves_analysis_but_suppresses_reply(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    settings: Settings,
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    activate_offer(offer)  # вывести из стартовой паузы (ADR-0016) — гейт триггера пройдёт
    thread.set_external_thread_id("gmail-supersede")
    older = _inbound(
        "Старое: дайте 1100 EUR?", "gmail-in-old", datetime(2026, 6, 4, 10, tzinfo=UTC)
    )
    thread.add_message(older)
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)

    newer = _inbound(
        "Новое: уже не актуально", "gmail-in-new", datetime(2026, 6, 4, 11, tzinfo=UTC)
    )
    fake = FakeNegotiationAnalyzer(
        status=AnalysisVerdict.PRICE_NEGOTIATION,  # рабочий статус — без устаревания был бы SENT
        suggested_reply="Готовы обсудить 1150 EUR.",
        confidence=0.9,
    )
    analyzer = AddInboundWhileAnalyzing(fake, sf, thread.id, newer)
    await AnalyzeIncomingUseCase(sf, analyzer, settings)(
        MessageAddedToThread(thread_id=thread.id, message_id=older.id)
    )

    assert fake.calls == 1
    async with session_scope(sf) as session:
        reloaded = await SqlAlchemyThreadRepository(session).get(thread.id)
    assert reloaded is not None
    # Анализ устаревшего письма сохранён — re-check гасит письмо, не знание.
    assert len(reloaded.analyses) == 1
    assert reloaded.analyses[0].message_id == older.id
    # Авто-ответ подавлён: устаревший черновик не уйдёт реплаем на новое письмо.
    assert [m for m in reloaded.messages if m.direction == MessageDirection.OUTBOUND] == []
    # Новое входящее на месте и теперь последнее.
    latest = reloaded.last_inbound()
    assert latest is not None and latest.id == newer.id
