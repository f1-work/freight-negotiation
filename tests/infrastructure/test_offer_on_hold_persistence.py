"""Персистентность `OfferContext.on_hold` (миграция 0001 + маппер roundtrip).

Реальный PostgreSQL (ADR-0009): рождение на паузе (ADR-0016) и снятие после
установки `our_price` доезжают до БД и обратно.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.platform.db.engine import create_session_factory, session_scope
from app.platform.persistence.offers import OfferContextRepository
from domain.services import create_offer
from tests._builders import activate_offer, make_offer_kwargs


async def test_on_hold_born_true_and_release_roundtrips(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    sf = create_session_factory(db_engine)
    offer, _thread = create_offer(**make_offer_kwargs())  # type: ignore[arg-type]
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(offer)

    async with session_scope(sf) as session:
        loaded = await OfferContextRepository(session).get_by_id(offer.id)
    assert loaded is not None
    assert loaded.on_hold is True  # рождён на паузе (ADR-0016)

    activate_offer(loaded)  # our_price + release_hold
    async with session_scope(sf) as session:
        await OfferContextRepository(session).save(loaded)

    async with session_scope(sf) as session:
        again = await OfferContextRepository(session).get_by_id(offer.id)
    assert again is not None
    assert again.on_hold is False
    assert again.our_price.is_defined
