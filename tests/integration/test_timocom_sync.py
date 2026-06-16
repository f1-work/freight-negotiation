"""`TimocomSyncService.run_once` на реальном PostgreSQL + fake-client.

Fake-client отдаёт записанные sandbox-фикстуры (search: 6 офферов с пустыми
контактами; details: 3 из них). Проверяем: ингест новых (offer+thread+outbox),
дедуп при повторе, пропуск fetch_details без новых, ингест оффера с пропущенными
полями (placeholder).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.platform.db.engine import create_session_factory
from app.platform.persistence.models import OfferContextModel, OutboxEventModel, ThreadModel
from app.timocom.mapper import TimocomOfferMapper
from app.timocom.sync import TimocomSyncService
from tests._fakes.timocom import FakeTimocomClient, load_fixture


def _service(engine: AsyncEngine, client: FakeTimocomClient) -> TimocomSyncService:
    return TimocomSyncService(
        create_session_factory(engine), client, TimocomOfferMapper(), max_results=30
    )


def _search_with_ids(ids: list[str]) -> dict[str, Any]:
    return {"payload": [{"id": i, "contactPerson": None, "customer": None} for i in ids]}


async def _count(session: AsyncSession, model: Any) -> int:
    return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def test_run_once_ingests_new_offers(
    db_engine: AsyncEngine, db_session: AsyncSession
) -> None:
    result = await _service(db_engine, FakeTimocomClient.from_fixtures()).run_once()

    # search вернул 6, все новые; details — только 3 → создано 3.
    assert result.fetched == 6
    assert result.new == 6
    assert result.created == 3

    assert await _count(db_session, OfferContextModel) == 3
    assert await _count(db_session, ThreadModel) == 3
    event_types = (await db_session.execute(select(OutboxEventModel.event_type))).scalars().all()
    assert "OfferContextCreated" in event_types
    assert "ThreadCreated" in event_types


async def test_second_run_creates_no_duplicates(
    db_engine: AsyncEngine, db_session: AsyncSession
) -> None:
    first = await _service(db_engine, FakeTimocomClient.from_fixtures()).run_once()
    assert first.created == 3

    second = await _service(db_engine, FakeTimocomClient.from_fixtures()).run_once()
    assert second.created == 0  # все известные офферы с деталями уже заведены

    assert await _count(db_session, OfferContextModel) == 3


async def test_no_new_offers_skips_details_fetch(
    db_engine: AsyncEngine, db_session: AsyncSession
) -> None:
    # Сначала заводим 3 оффера из фикстур.
    await _service(db_engine, FakeTimocomClient.from_fixtures()).run_once()

    known_ids = [d["id"] for d in load_fixture("details.json")["payload"]]
    fake = FakeTimocomClient(_search_with_ids(known_ids), {"payload": []})
    result = await _service(db_engine, fake).run_once()

    assert result.new == 0
    assert result.created == 0
    assert fake.details_calls == []  # без новых — fetch_details не вызывается


async def test_offer_with_missing_fields_is_still_ingested(
    db_engine: AsyncEngine, db_session: AsyncSession
) -> None:
    dirty_detail: dict[str, Any] = {
        "id": "DIRTY-1",
        "customer": {"name": ""},
        "contactPerson": {"firstName": "", "lastName": "", "email": None},
        "price": {},
        "loadingPlaces": [],
        "vehicleProperties": {},
        "freightDescription": None,
    }
    fake = FakeTimocomClient(_search_with_ids(["DIRTY-1"]), {"payload": [dirty_detail]})

    result = await _service(db_engine, fake).run_once()

    assert result.created == 1
    assert await _count(db_session, OfferContextModel) == 1
    row = (await db_session.execute(select(OfferContextModel))).scalar_one()
    assert row.timocom_id == "DIRTY-1"
    assert row.customer_name == "N/A"  # placeholder вместо пустого
