"""Send-time re-check паузы (ADR-0013): Hold, взятый в окне LLM-вызова, гасит авто-ответ.

Гейт на триггере проходит (оффер активен), менеджер ставит паузу, пока LLM думает.
Реальный PostgreSQL, LLM — fake с side effect'ом «пауза в полёте». Статус рабочий
(`PRICE_NEGOTIATION`), черновик и уверенность валидные — без перечитки `on_hold`
в `_persist` письмо бы ушло. Анализ при этом сохраняется (Hold гасит письмо, не знание).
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
    OfferId,
)
from tests._builders import activate_offer, make_offer_kwargs
from tests._fakes.llm import FakeNegotiationAnalyzer


class HoldWhileAnalyzing(NegotiationAnalyzer):
    """Обёртка fake-анализатора: внутри `analyze` ставит оффер на паузу.

    Симулирует менеджера, нажавшего ⏸ в окне LLM-вызова: гейт на триггере уже
    пройден, пауза появляется до `_persist`.
    """

    def __init__(
        self,
        inner: FakeNegotiationAnalyzer,
        session_factory: async_sessionmaker[AsyncSession],
        offer_id: OfferId,
    ) -> None:
        self._inner = inner
        self._session_factory = session_factory
        self._offer_id = offer_id

    async def analyze(
        self,
        thread: Thread,
        offer: OfferContext,
        current_date: date,
    ) -> NegotiationAnalysis:
        result = await self._inner.analyze(thread, offer, current_date)
        async with session_scope(self._session_factory) as session:
            repo = OfferContextRepository(session)
            held = await repo.get_by_id(self._offer_id)
            assert held is not None
            held.place_on_hold()
            await repo.save(held)
        return result


async def test_hold_taken_during_llm_suppresses_reply(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    settings: Settings,
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    activate_offer(offer)  # вывести из стартовой паузы (ADR-0016) — гейт триггера пройдёт
    thread.set_external_thread_id("gmail-hold-race")
    inbound = Message(
        id=MessageId.generate(),
        text="Какие сроки доставки?",
        created_at=datetime(2026, 6, 4, 10, tzinfo=UTC),
        direction=MessageDirection.INBOUND,
        external_ref=ExternalMessageRef(MessageSource.EMAIL, "gmail-in-hold-race"),
    )
    thread.add_message(inbound)
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)

    fake = FakeNegotiationAnalyzer(
        status=AnalysisVerdict.PRICE_NEGOTIATION,  # рабочий статус — без паузы был бы SENT
        suggested_reply="Доставка за 3 дня, готовы за 1150 EUR.",
        confidence=0.9,
    )
    analyzer = HoldWhileAnalyzing(fake, sf, offer.id)
    await AnalyzeIncomingUseCase(sf, analyzer, settings)(
        MessageAddedToThread(thread_id=thread.id, message_id=inbound.id)
    )

    assert fake.calls == 1
    async with session_scope(sf) as session:
        offer2 = await OfferContextRepository(session).get_by_id(offer.id)
        thr = await SqlAlchemyThreadRepository(session).get(thread.id)
    assert offer2 is not None and offer2.on_hold is True  # пауза менеджера не потеряна
    assert thr is not None
    assert len(thr.analyses) == 1  # анализ сохранён — Hold гасит письмо, не знание
    # Авто-ответ цикла подавлён re-check'ом — OUTBOUND-сообщения нет.
    assert [m for m in thr.messages if m.direction == MessageDirection.OUTBOUND] == []
