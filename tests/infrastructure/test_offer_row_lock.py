"""Row-lock на write-путях оффера (ADR-0017): конкурентные изменения не теряются.

Сценарий lost update до фикса: два писателя читают оффер, каждый меняет своё
поле, `save()` пишет ВСЕ колонки — второй коммит молча откатывает первое
изменение. С `get_by_id(for_update=True)` второй писатель ждёт коммита первого
и перечитывает уже обновлённую строку — выживают оба изменения.

Транзакция A держит лок явно (вердикт), задача B (пауза менеджера) виснет на
`SELECT ... FOR UPDATE` до коммита A — порядок детерминирован, тест не флачит.
"""

from __future__ import annotations

import asyncio

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.platform.db.engine import create_session_factory, session_scope
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from domain.services import create_offer
from domain.value_objects import AnalysisVerdict
from tests._builders import activate_offer, make_offer_kwargs


async def test_concurrent_writers_keep_both_changes(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    offer, thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    activate_offer(offer)  # on_hold=False — паузу поставит писатель B
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)
        await SqlAlchemyThreadRepository(session).save(thread)

    async def writer_b_place_hold() -> None:
        # Менеджер ставит паузу; SELECT FOR UPDATE ждёт, пока A не закоммитит.
        async with session_scope(sf) as session:
            repo = OfferContextRepository(session)
            held = await repo.get_by_id(offer.id, for_update=True)
            assert held is not None
            held.place_on_hold()
            await repo.save(held)

    # Писатель A: держит row-lock, меняет статус; B стартует под чужим локом.
    async with session_scope(sf) as session:
        repo_a = OfferContextRepository(session)
        offer_a = await repo_a.get_by_id(offer.id, for_update=True)
        assert offer_a is not None

        task_b = asyncio.create_task(writer_b_place_hold())
        await asyncio.sleep(0.2)  # B дошёл до SELECT и ждёт лок
        assert not task_b.done()  # лок реально держит конкурента

        offer_a.apply_verdict(AnalysisVerdict.PRICE_NEGOTIATION)
        await repo_a.save(offer_a)
    # commit A → лок снят → B перечитывает свежую строку и коммитит паузу.
    await asyncio.wait_for(task_b, timeout=5)

    async with session_scope(sf) as session:
        final = await OfferContextRepository(session).get_by_id(offer.id)
    assert final is not None
    assert final.last_verdict is AnalysisVerdict.PRICE_NEGOTIATION  # изменение A на месте
    assert final.on_hold is True  # изменение B не потеряно — lost update нет
