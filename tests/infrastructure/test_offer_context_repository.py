"""Тесты ``OfferContextRepository`` на реальном PostgreSQL (ADR-0009)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.platform.persistence.models import OutboxEventModel
from app.platform.persistence.offers import OfferContextRepository
from domain.aggregates import OfferContext
from domain.value_objects import (
    AnalysisVerdict,
    CargoInfo,
    Currency,
    Customer,
    OfferContact,
    OfferContextPrice,
    OfferId,
    OfferLifecycle,
    RoutePoint,
    TimocomId,
    VehicleBody,
    VehicleProperties,
)


def _build_offer(*, timocom_id: str = "TC-1") -> OfferContext:
    return OfferContext.create(
        offer_id=OfferId.generate(),
        timocom_id=TimocomId(timocom_id),
        customer_price=OfferContextPrice(
            amount=Decimal("1000.00"),
            currency=Currency.EUR,
        ),
        loading=[RoutePoint(country="DE", city="Hamburg", postal_code="20457")],
        unloading=[RoutePoint(country="PL", city="Warsaw", postal_code="00-001")],
        cargo=CargoInfo(
            freight_description="Pallets",
            length_m=10.0,
            weight_t=20.0,
        ),
        vehicle_properties=VehicleProperties(body=[VehicleBody.CURTAIN_SIDER]),
        customer=Customer(name="ACME GmbH"),
        contact=OfferContact(
            first_name="Jane",
            last_name="Doe",
            email="j@acme.de",
        ),
        creation_datetime=datetime(2026, 5, 20, tzinfo=UTC),
    )


async def test_save_and_get_by_id(db_session: AsyncSession) -> None:
    repo = OfferContextRepository(db_session)
    offer = _build_offer()

    await repo.save(offer)
    await db_session.commit()

    loaded = await repo.get_by_id(offer.id)

    assert loaded is not None
    assert loaded.id == offer.id
    assert loaded.timocom_id == offer.timocom_id
    assert loaded.customer.name == "ACME GmbH"
    assert loaded.customer_price.amount == Decimal("1000.00")
    assert loaded.customer_price.currency == Currency.EUR
    assert loaded.our_price.is_empty
    assert len(loaded.loading) == 1
    assert loaded.loading[0].city == "Hamburg"
    assert loaded.unloading[0].country == "PL"
    assert loaded.cargo.length_m == 10.0
    assert VehicleBody.CURTAIN_SIDER in loaded.vehicle_properties.body
    assert loaded.lifecycle is OfferLifecycle.ACTIVE
    assert loaded.last_verdict is None


async def test_get_by_timocom_id(db_session: AsyncSession) -> None:
    repo = OfferContextRepository(db_session)
    offer = _build_offer(timocom_id="UNIQUE-XYZ")
    await repo.save(offer)
    await db_session.commit()

    loaded = await repo.get_by_timocom_id(TimocomId("UNIQUE-XYZ"))

    assert loaded is not None
    assert loaded.id == offer.id


async def test_get_by_id_returns_none_when_missing(
    db_session: AsyncSession,
) -> None:
    repo = OfferContextRepository(db_session)
    assert await repo.get_by_id(OfferId.generate()) is None


async def test_get_by_timocom_id_returns_none_when_missing(
    db_session: AsyncSession,
) -> None:
    repo = OfferContextRepository(db_session)
    assert await repo.get_by_timocom_id(TimocomId("NO-SUCH-ID")) is None


async def test_save_writes_outbox_event(db_session: AsyncSession) -> None:
    repo = OfferContextRepository(db_session)
    offer = _build_offer()
    await repo.save(offer)
    await db_session.commit()

    rows = (await db_session.execute(select(OutboxEventModel))).scalars().all()

    assert len(rows) == 1
    assert rows[0].event_type == "OfferContextCreated"
    assert rows[0].payload["offer_id"] == str(offer.id)
    assert rows[0].sent_at is None


async def test_save_is_upsert(db_session: AsyncSession) -> None:
    """Повторное сохранение существующего агрегата делает UPDATE, а не падает."""
    repo = OfferContextRepository(db_session)
    offer = _build_offer()
    await repo.save(offer)
    await db_session.commit()

    loaded = await repo.get_by_id(offer.id)
    assert loaded is not None
    loaded.apply_verdict(AnalysisVerdict.ACCEPTED)
    loaded.update_our_price(OfferContextPrice(amount=Decimal("1100.00"), currency=Currency.EUR))
    await repo.save(loaded)
    await db_session.commit()

    reloaded = await repo.get_by_id(offer.id)
    assert reloaded is not None
    assert reloaded.lifecycle is OfferLifecycle.ACCEPTED
    assert reloaded.last_verdict is AnalysisVerdict.ACCEPTED
    assert reloaded.our_price.amount == Decimal("1100.00")
    assert reloaded.our_price.currency == Currency.EUR


async def test_terminal_verdict_emits_outbox_events(
    db_session: AsyncSession,
) -> None:
    repo = OfferContextRepository(db_session)
    offer = _build_offer()
    await repo.save(offer)
    await db_session.commit()

    loaded = await repo.get_by_id(offer.id)
    assert loaded is not None
    loaded.apply_verdict(AnalysisVerdict.ACCEPTED)
    await repo.save(loaded)
    await db_session.commit()

    rows = (
        (await db_session.execute(select(OutboxEventModel).order_by(OutboxEventModel.created_at)))
        .scalars()
        .all()
    )

    by_type = {row.event_type: row for row in rows}
    # Вердикт и lifecycle коммитятся одной транзакцией → created_at равны,
    # порядок между ними недетерминирован — сверяем по составу.
    assert set(by_type) == {
        "OfferContextCreated",
        "OfferLastVerdictChanged",
        "OfferLifecycleChanged",
    }

    verdict_row = by_type["OfferLastVerdictChanged"]
    assert verdict_row.payload["old_verdict"] is None
    assert verdict_row.payload["new_verdict"] == "accepted"
    lifecycle_row = by_type["OfferLifecycleChanged"]
    assert lifecycle_row.payload["old_lifecycle"] == "active"
    assert lifecycle_row.payload["new_lifecycle"] == "accepted"
