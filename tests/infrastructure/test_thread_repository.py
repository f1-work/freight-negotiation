"""Тесты ``SqlAlchemyThreadRepository`` на реальном PostgreSQL (ADR-0009)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.platform.persistence.models import OutboxEventModel
from app.platform.persistence.offers import OfferContextRepository
from app.platform.persistence.threads import SqlAlchemyThreadRepository
from domain.aggregates import OfferContext, Thread
from domain.entities import IncomingMessage, Message
from domain.value_objects import (
    CargoInfo,
    Currency,
    Customer,
    ExternalMessageRef,
    MessageId,
    MessageSource,
    OfferContact,
    OfferContextPrice,
    OfferId,
    RoutePoint,
    ThreadId,
    TimocomId,
    VehicleBody,
    VehicleProperties,
)


async def _persist_offer(db_session: AsyncSession) -> OfferId:
    """Сохраняет один OfferContext — чтобы был FK для threads.offer_id."""
    offer = OfferContext.create(
        offer_id=OfferId.generate(),
        timocom_id=TimocomId("TC-THREAD-TEST"),
        customer_price=OfferContextPrice(
            amount=Decimal("1000.00"),
            currency=Currency.EUR,
        ),
        loading=[RoutePoint(country="DE", city="Hamburg", postal_code="20457")],
        unloading=[RoutePoint(country="PL", city="Warsaw", postal_code="00-001")],
        cargo=CargoInfo(freight_description="Pallets"),
        vehicle_properties=VehicleProperties(body=[VehicleBody.CURTAIN_SIDER]),
        customer=Customer(name="ACME"),
        contact=OfferContact(first_name="J", last_name="D"),
        creation_datetime=datetime(2026, 5, 20, tzinfo=UTC),
    )
    await OfferContextRepository(db_session).save(offer)
    await db_session.commit()
    return offer.id


async def test_save_and_load_via_external_thread_id(
    db_session: AsyncSession,
) -> None:
    offer_id = await _persist_offer(db_session)
    repo = SqlAlchemyThreadRepository(db_session)

    thread = Thread.create(ThreadId.generate(), offer_id)
    thread.set_external_thread_id("gmail-thread-xyz")

    outbound = Message.create_outbound(
        message_id=MessageId.generate(),
        text="Hello, here is our offer.",
        created_at=datetime(2026, 5, 20, 10, 0, tzinfo=UTC),
    )
    thread.add_message(outbound)

    await repo.save(thread)
    await db_session.commit()

    loaded = await repo.find_by_external_thread_id("gmail-thread-xyz")

    assert loaded is not None
    assert loaded.id == thread.id
    assert loaded.offer_id == offer_id
    assert loaded.external_thread_id == "gmail-thread-xyz"
    assert len(loaded.messages) == 1
    assert loaded.messages[0].id == outbound.id
    assert loaded.messages[0].text == "Hello, here is our offer."
    assert loaded.messages[0].external_ref is None


async def test_find_by_external_thread_id_returns_none_when_missing(
    db_session: AsyncSession,
) -> None:
    repo = SqlAlchemyThreadRepository(db_session)
    assert await repo.find_by_external_thread_id("no-such-id") is None


async def test_inbound_message_roundtrips_with_external_ref(
    db_session: AsyncSession,
) -> None:
    offer_id = await _persist_offer(db_session)
    repo = SqlAlchemyThreadRepository(db_session)

    thread = Thread.create(ThreadId.generate(), offer_id)
    thread.set_external_thread_id("gmail-abc")
    thread.add_message(
        Message.create_outbound(
            message_id=MessageId.generate(),
            text="our offer",
            created_at=datetime(2026, 5, 20, 9, 0, tzinfo=UTC),
        )
    )

    incoming = IncomingMessage(
        source=MessageSource.EMAIL,
        external_message_id="<msg-123@example.com>",
        external_thread_id="gmail-abc",
        text="customer reply",
        sent_at=datetime(2026, 5, 21, 10, 0, tzinfo=UTC),
    )
    inbound = Message.from_incoming(MessageId.generate(), incoming)
    thread.add_message(inbound)

    await repo.save(thread)
    await db_session.commit()

    ref = ExternalMessageRef(
        source=MessageSource.EMAIL,
        external_message_id="<msg-123@example.com>",
    )
    assert await repo.exists_by_external_ref(ref) is True

    found = await repo.find_by_external_thread_id("gmail-abc")
    assert found is not None
    assert len(found.messages) == 2
    inbound_loaded = next(m for m in found.messages if m.external_ref == ref)
    assert inbound_loaded.text == "customer reply"


async def test_save_writes_outbox_events(db_session: AsyncSession) -> None:
    offer_id = await _persist_offer(db_session)
    repo = SqlAlchemyThreadRepository(db_session)

    thread = Thread.create(ThreadId.generate(), offer_id)
    thread.set_external_thread_id("gmail-evt")
    thread.add_message(
        Message.create_outbound(
            message_id=MessageId.generate(),
            text="msg",
            created_at=datetime(2026, 5, 20, 11, 0, tzinfo=UTC),
        )
    )

    await repo.save(thread)
    await db_session.commit()

    # ``_persist_offer`` уже записал один ``OfferContextCreated`` в outbox.
    # Отфильтровываем события треда, чтобы тест не зависел от этого.
    rows = (
        (
            await db_session.execute(
                select(OutboxEventModel).where(OutboxEventModel.event_type != "OfferContextCreated")
            )
        )
        .scalars()
        .all()
    )

    # Все три события треда коммитятся одной транзакцией → ``created_at`` равны,
    # порядок между ними в outbox недетерминирован — сверяем по составу.
    event_types = {row.event_type for row in rows}
    assert event_types == {
        "ThreadCreated",
        "ThreadExternalIdSet",
        "MessageAddedToThread",
    }


async def test_stale_save_does_not_null_external_thread_id(
    db_session: AsyncSession,
) -> None:
    """Сохранение устаревшего агрегата не перетирает уже сохранённый external_thread_id."""
    offer_id = await _persist_offer(db_session)
    repo = SqlAlchemyThreadRepository(db_session)
    thread_id = ThreadId.generate()

    thread = Thread.create(thread_id, offer_id)
    thread.set_external_thread_id("gmail-anchor")
    await repo.save(thread)
    await db_session.commit()

    # Устаревший агрегат: создан с тем же id, но без external_thread_id —
    # имитирует writer, загрузивший тред до установки якоря.
    stale = Thread.create(thread_id, offer_id)
    await repo.save(stale)
    await db_session.commit()

    reloaded = await repo.get(thread_id)
    assert reloaded is not None
    assert reloaded.external_thread_id == "gmail-anchor"


async def test_save_is_idempotent_for_messages(
    db_session: AsyncSession,
) -> None:
    """Повторное сохранение треда с теми же сообщениями не должно падать."""
    offer_id = await _persist_offer(db_session)
    repo = SqlAlchemyThreadRepository(db_session)

    thread = Thread.create(ThreadId.generate(), offer_id)
    msg = Message.create_outbound(
        message_id=MessageId.generate(),
        text="hi",
        created_at=datetime(2026, 5, 20, 12, 0, tzinfo=UTC),
    )
    thread.add_message(msg)

    await repo.save(thread)
    await db_session.commit()

    # Перезагружаем и сохраняем ещё раз — id сообщения уже в БД.
    reloaded = await repo._load(thread.id)
    await repo.save(reloaded)
    await db_session.commit()

    # Финальное количество сообщений всё ещё 1.
    again = await repo._load(thread.id)
    assert len(again.messages) == 1
