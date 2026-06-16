"""Двунаправленные мапперы между доменной моделью и ORM SQLAlchemy.

Функции в этом модуле — единственный код, связывающий два представления.
Их используют репозитории; больше никто пересекать границу не должен.

Соглашения:

* ``Decimal`` сериализуется в JSON как строка — чтобы не потерять точность.
* ``date`` / ``datetime`` сериализуются в ISO-8601 строки.
* Строковые enum'ы сериализуются через ``.value``.
* Value object'ы, которые могут быть «пустыми» (``OfferContextPrice``),
  сериализуются как ``None`` — чтобы JSONB-документ оставался компактным
  и однозначным.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from app.platform.persistence.models import (
    MessageModel,
    NegotiationAnalysisModel,
    OfferContextModel,
    ThreadModel,
)
from domain.aggregates import OfferContext, Thread
from domain.entities import Message, NegotiationAnalysis
from domain.value_objects import (
    CargoInfo,
    Currency,
    Customer,
    ExternalMessageRef,
    MessageId,
    NegotiationAnalysisId,
    NegotiationPrice,
    OfferContact,
    OfferContextPrice,
    OfferId,
    RoutePoint,
    ThreadId,
    TimocomId,
    VehicleBody,
    VehicleEquipment,
    VehicleProperties,
    VehicleSwapBody,
    VehicleType,
)

# ===========================================================================
# Value object'ы <-> JSON
# ===========================================================================


def offer_context_price_to_json(price: OfferContextPrice) -> dict[str, Any] | None:
    """Пустая цена → ``None``; иначе ``{amount, currency}``.

    ``amount`` и ``currency`` у ``OfferContextPrice`` задаются только вместе —
    проверка любого из них на None отделяет пустую цену от заданной.
    """
    if price.amount is None or price.currency is None:
        return None
    return {
        "amount": str(price.amount),
        "currency": price.currency.value,
    }


def offer_context_price_from_json(
    data: dict[str, Any] | None,
) -> OfferContextPrice:
    if data is None:
        return OfferContextPrice()
    return OfferContextPrice(
        amount=Decimal(data["amount"]),
        currency=Currency(data["currency"]),
    )


def route_point_to_json(point: RoutePoint) -> dict[str, Any]:
    return {
        "country": point.country,
        "city": point.city,
        "postal_code": point.postal_code,
        "scheduled_date": (
            point.scheduled_date.isoformat() if point.scheduled_date is not None else None
        ),
    }


def route_point_from_json(data: dict[str, Any]) -> RoutePoint:
    scheduled = data.get("scheduled_date")
    return RoutePoint(
        country=data["country"],
        city=data["city"],
        postal_code=data["postal_code"],
        scheduled_date=date.fromisoformat(scheduled) if scheduled else None,
    )


def cargo_info_to_json(cargo: CargoInfo) -> dict[str, Any]:
    return {
        "freight_description": cargo.freight_description,
        "length_m": cargo.length_m,
        "weight_t": cargo.weight_t,
        "distance_km": cargo.distance_km,
    }


def cargo_info_from_json(data: dict[str, Any]) -> CargoInfo:
    return CargoInfo(
        freight_description=data.get("freight_description"),
        length_m=data.get("length_m"),
        weight_t=data.get("weight_t"),
        distance_km=data.get("distance_km"),
    )


def vehicle_properties_to_json(vp: VehicleProperties) -> dict[str, Any]:
    return {
        "body": [item.value for item in vp.body],
        "type": [item.value for item in vp.type],
        "swap_body": [item.value for item in vp.swap_body],
        "equipment": [item.value for item in vp.equipment],
    }


def vehicle_properties_from_json(data: dict[str, Any]) -> VehicleProperties:
    return VehicleProperties(
        body=tuple(VehicleBody(v) for v in data.get("body", [])),
        type=tuple(VehicleType(v) for v in data.get("type", [])),
        swap_body=tuple(VehicleSwapBody(v) for v in data.get("swap_body", [])),
        equipment=tuple(VehicleEquipment(v) for v in data.get("equipment", [])),
    )


def negotiation_price_to_json(price: NegotiationPrice) -> dict[str, Any]:
    def _opt(p: OfferContextPrice | None) -> dict[str, Any] | None:
        return offer_context_price_to_json(p) if p is not None else None

    return {
        "original_offer_price": _opt(price.original_offer_price),
        "our_offered_price": _opt(price.our_offered_price),
        "customer_counter_price": _opt(price.customer_counter_price),
        "price_comment": price.price_comment,
    }


def negotiation_price_from_json(data: dict[str, Any]) -> NegotiationPrice:
    def _opt(key: str) -> OfferContextPrice | None:
        v = data.get(key)
        return offer_context_price_from_json(v) if v is not None else None

    return NegotiationPrice(
        original_offer_price=_opt("original_offer_price"),
        our_offered_price=_opt("our_offered_price"),
        customer_counter_price=_opt("customer_counter_price"),
        price_comment=data.get("price_comment"),
    )


# ===========================================================================
# OfferContext <-> OfferContextModel
# ===========================================================================


def offer_context_to_row(offer: OfferContext) -> dict[str, Any]:
    """Плоский dict значений колонок для INSERT / UPSERT.

    ``created_at`` / ``updated_at`` сознательно не передаём — их выставит
    БД через ``server_default`` / ``onupdate``.
    """
    return {
        "id": offer.id.value,
        "timocom_id": offer.timocom_id.value,
        "customer_price": offer_context_price_to_json(offer.customer_price),
        "our_price": offer_context_price_to_json(offer.our_price),
        "loading": [route_point_to_json(p) for p in offer.loading],
        "unloading": [route_point_to_json(p) for p in offer.unloading],
        "cargo": cargo_info_to_json(offer.cargo),
        "vehicle_properties": vehicle_properties_to_json(offer.vehicle_properties),
        "customer_name": offer.customer.name,
        "contact_first_name": offer.contact.first_name,
        "contact_last_name": offer.contact.last_name,
        "contact_email": offer.contact.email,
        "lifecycle": offer.lifecycle,
        "last_verdict": offer.last_verdict,
        "on_hold": offer.on_hold,
        "creation_datetime": offer.creation_datetime,
    }


def offer_context_from_row(
    row: OfferContextModel,
    thread_id: ThreadId | None = None,
) -> OfferContext:
    # Underscore-kwargs — задокументированный канал регидрации: защищённое
    # состояние передаётся из БД напрямую, без повторного эмита событий.
    return OfferContext(
        id=OfferId(value=row.id),
        timocom_id=TimocomId(value=row.timocom_id),
        customer_price=offer_context_price_from_json(row.customer_price),
        loading=tuple(route_point_from_json(p) for p in row.loading),
        unloading=tuple(route_point_from_json(p) for p in row.unloading),
        cargo=cargo_info_from_json(row.cargo),
        vehicle_properties=vehicle_properties_from_json(row.vehicle_properties),
        customer=Customer(name=row.customer_name),
        contact=OfferContact(
            first_name=row.contact_first_name,
            last_name=row.contact_last_name,
            email=row.contact_email,
        ),
        _our_price=offer_context_price_from_json(row.our_price),
        _lifecycle=row.lifecycle,
        _last_verdict=row.last_verdict,
        _on_hold=row.on_hold,
        creation_datetime=row.creation_datetime,
        _thread_id=thread_id,
    )


# ===========================================================================
# Thread <-> ThreadModel
# ===========================================================================


def thread_to_row(thread: Thread) -> dict[str, Any]:
    """Строка Thread. ``created_at`` / ``updated_at`` приходят из домена."""
    return {
        "id": thread.id.value,
        "offer_id": thread.offer_id.value,
        "external_thread_id": thread.external_thread_id,
        "created_at": thread.created_at,
        "updated_at": thread.updated_at,
    }


def thread_from_row(
    row: ThreadModel,
    messages: list[Message],
    analyses: list[NegotiationAnalysis],
) -> Thread:
    thread = Thread(
        id=ThreadId(value=row.id),
        offer_id=OfferId(value=row.offer_id),
        _external_thread_id=row.external_thread_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )
    # Прямое присваивание атрибутов — задокументированный способ
    # регидрации мутабельного агрегата без повторного эмита событий
    # создания.
    thread._messages = list(messages)
    thread._analyses = list(analyses)
    return thread


# ===========================================================================
# Message <-> MessageModel
# ===========================================================================


def message_to_row(thread_id: ThreadId, message: Message) -> dict[str, Any]:
    ref = message.external_ref
    return {
        "id": message.id.value,
        "thread_id": thread_id.value,
        "text": message.text,
        "direction": message.direction,
        "created_at": message.created_at,
        "external_source": ref.source if ref is not None else None,
        "external_message_id": ref.external_message_id if ref is not None else None,
    }


def message_from_row(row: MessageModel) -> Message:
    ref: ExternalMessageRef | None = None
    if row.external_source is not None and row.external_message_id is not None:
        ref = ExternalMessageRef(
            source=row.external_source,
            external_message_id=row.external_message_id,
        )
    return Message(
        id=MessageId(value=row.id),
        # Колонка nullable исторически; доменный Message требует текст —
        # легаси-NULL регидрируем пустой строкой.
        text=row.text or "",
        created_at=row.created_at,
        direction=row.direction,
        external_ref=ref,
    )


# ===========================================================================
# NegotiationAnalysis <-> NegotiationAnalysisModel
# ===========================================================================


def negotiation_analysis_to_row(
    thread_id: ThreadId,
    analysis: NegotiationAnalysis,
) -> dict[str, Any]:
    return {
        "id": analysis.id.value,
        "thread_id": thread_id.value,
        "message_id": analysis.message_id.value,
        "status": analysis.status,
        "clean_reply": analysis.clean_reply,
        "summary": analysis.summary,
        "customer_intent": analysis.customer_intent,
        "price": negotiation_price_to_json(analysis.price),
        "requested_info": list(analysis.requested_info),
        "important_facts": list(analysis.important_facts),
        "suggested_reply": analysis.suggested_reply,
        "confidence": analysis.confidence,
        "created_at": analysis.created_at,
    }


def negotiation_analysis_from_row(
    row: NegotiationAnalysisModel,
) -> NegotiationAnalysis:
    return NegotiationAnalysis(
        id=NegotiationAnalysisId(value=row.id),
        message_id=MessageId(value=row.message_id),
        status=row.status,
        clean_reply=row.clean_reply,
        summary=row.summary,
        customer_intent=row.customer_intent,
        price=negotiation_price_from_json(row.price),
        requested_info=list(row.requested_info),
        important_facts=list(row.important_facts),
        suggested_reply=row.suggested_reply,
        confidence=row.confidence,
        created_at=row.created_at,
    )
