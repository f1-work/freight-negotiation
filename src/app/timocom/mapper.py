"""`TimocomOfferMapper` — ACL: detail-запись TimoCom (wire-JSON) → доменные VO.

Граница контекста: TimoCom-формат — инфраструктурная деталь, домен про него не
знает. Маппер чистый (без I/O), логирует через `structlog`.

Best-effort: ни один оффер не теряем. Недостающие обязательные поля заполняются
placeholder'ом (`"N/A"`), кривая цена → пустая, неизвестные значения enum'ов
транспорта выбрасываются поштучно — на КАЖДУЮ подстановку WARN (`timocom_id` +
поле), чтобы «без пропусков» не означало «молча».

Подмена почты: при заданном `contact_email_override` адрес контакта перекрывается
для КАЖДОГО оффера (welcome берёт `offer.contact.email`).
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from enum import EnumMeta
from typing import Any

import structlog

from domain.aggregates import OfferContext, Thread
from domain.services import create_offer
from domain.value_objects import (
    CargoInfo,
    Currency,
    Customer,
    OfferContact,
    OfferContextPrice,
    OfferId,
    RoutePoint,
    TimocomId,
    VehicleBody,
    VehicleEquipment,
    VehicleProperties,
    VehicleSwapBody,
    VehicleType,
)

_PLACEHOLDER = "N/A"
# Тот же контракт e-mail, что в `OfferContact` (VO принимает валидный либо None).
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class TimocomOfferMapper:
    def __init__(self, contact_email_override: str | None = None) -> None:
        self._override = contact_email_override
        self._log = structlog.get_logger("timocom.mapper")

    def to_offer(self, detail: dict[str, Any]) -> tuple[OfferContext, Thread]:
        """Строит пару (OfferContext, Thread) из detail-записи через `create_offer`."""
        tid = detail["id"]
        return create_offer(
            offer_id=OfferId.generate(),
            timocom_id=TimocomId(tid),
            customer_price=self._price(detail, tid),
            loading=self._route(detail, "LOADING", "loading", tid),
            unloading=self._route(detail, "UNLOADING", "unloading", tid),
            cargo=self._cargo(detail),
            vehicle_properties=self._vehicle(detail, tid),
            customer=self._customer(detail, tid),
            contact=self._contact(detail, tid),
            creation_datetime=self._creation_dt(detail, tid),
        )

    # --- участники -----------------------------------------------------------

    def _customer(self, detail: dict[str, Any], tid: str) -> Customer:
        name = (detail.get("customer") or {}).get("name")
        return Customer(name=self._nonempty(name, field="customer.name", tid=tid))

    def _contact(self, detail: dict[str, Any], tid: str) -> OfferContact:
        cp = detail.get("contactPerson") or {}
        return OfferContact(
            first_name=self._nonempty(cp.get("firstName"), field="contact.first_name", tid=tid),
            last_name=self._nonempty(cp.get("lastName"), field="contact.last_name", tid=tid),
            email=self._email(cp, tid),
        )

    def _email(self, cp: dict[str, Any], tid: str) -> str | None:
        if self._override:
            return self._override
        raw = (cp.get("email") or "").strip()
        if raw and _EMAIL_RE.match(raw):
            return raw
        self._log.warning("timocom.map.email_dropped", timocom_id=tid, value=raw or None)
        return None

    # --- цена ----------------------------------------------------------------

    def _price(self, detail: dict[str, Any], tid: str) -> OfferContextPrice:
        price = detail.get("price") or {}
        amount = price.get("amount")
        currency = price.get("currency")
        if amount is None or currency is None:
            self._log.warning("timocom.map.price_empty", timocom_id=tid, reason="missing")
            return OfferContextPrice()
        try:
            amount_dec = Decimal(str(amount))
        except (InvalidOperation, ValueError):
            self._log.warning("timocom.map.price_empty", timocom_id=tid, reason="bad_amount")
            return OfferContextPrice()
        if amount_dec <= 0:
            self._log.warning("timocom.map.price_empty", timocom_id=tid, reason="non_positive")
            return OfferContextPrice()
        try:
            cur = Currency(currency)
        except ValueError:
            self._log.warning(
                "timocom.map.price_empty",
                timocom_id=tid,
                reason="unknown_currency",
                value=currency,
            )
            return OfferContextPrice()
        return OfferContextPrice(amount=amount_dec, currency=cur)

    # --- маршрут -------------------------------------------------------------

    def _route(
        self, detail: dict[str, Any], loading_type: str, side: str, tid: str
    ) -> list[RoutePoint]:
        points: list[RoutePoint] = []
        for place in detail.get("loadingPlaces") or []:
            if place.get("loadingType") != loading_type:
                continue
            addr = place.get("address") or {}
            points.append(
                RoutePoint(
                    country=self._nonempty(addr.get("country"), field=f"{side}.country", tid=tid),
                    city=self._nonempty(addr.get("city"), field=f"{side}.city", tid=tid),
                    postal_code=self._nonempty(
                        addr.get("postalCode"), field=f"{side}.postal_code", tid=tid
                    ),
                    scheduled_date=self._date(place.get("earliestLoadingDate")),
                )
            )
        if not points:
            # create_offer требует ≥1 точку с каждой стороны — синтезируем заглушку.
            self._log.warning("timocom.map.route_synthesized", timocom_id=tid, side=side)
            points.append(
                RoutePoint(country=_PLACEHOLDER, city=_PLACEHOLDER, postal_code=_PLACEHOLDER)
            )
        return points

    # --- груз ----------------------------------------------------------------

    def _cargo(self, detail: dict[str, Any]) -> CargoInfo:
        return CargoInfo(
            freight_description=detail.get("freightDescription") or None,
            length_m=self._positive_float(detail.get("length_m")),
            weight_t=self._positive_float(detail.get("weight_t")),
            distance_km=self._positive_int(detail.get("distance_km")),
        )

    # --- транспорт -----------------------------------------------------------

    def _vehicle(self, detail: dict[str, Any], tid: str) -> VehicleProperties:
        vp = detail.get("vehicleProperties") or {}
        return VehicleProperties(
            body=self._enum_list(vp.get("body"), VehicleBody, "body", tid),
            type=self._enum_list(vp.get("type"), VehicleType, "type", tid),
            swap_body=self._enum_list(vp.get("swapBody"), VehicleSwapBody, "swap_body", tid),
            equipment=self._enum_list(vp.get("equipment"), VehicleEquipment, "equipment", tid),
        )

    def _enum_list(self, values: Any, enum_cls: EnumMeta, group: str, tid: str) -> tuple[Any, ...]:
        result: list[Any] = []
        for value in values or []:
            try:
                result.append(enum_cls(value))
            except ValueError:
                self._log.warning(
                    "timocom.map.enum_dropped", timocom_id=tid, group=group, value=value
                )
        return tuple(result)

    # --- время ---------------------------------------------------------------

    def _creation_dt(self, detail: dict[str, Any], tid: str) -> datetime | None:
        raw = detail.get("creationDateTime")
        if not raw:
            return None
        try:
            return datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        except ValueError:
            self._log.warning("timocom.map.bad_datetime", timocom_id=tid, value=raw)
            return None

    # --- примитивы -----------------------------------------------------------

    def _nonempty(self, value: Any, *, field: str, tid: str) -> str:
        if value and str(value).strip():
            return str(value)
        self._log.warning("timocom.map.placeholder", timocom_id=tid, field=field)
        return _PLACEHOLDER

    @staticmethod
    def _date(raw: Any) -> date | None:
        if not raw:
            return None
        try:
            return date.fromisoformat(str(raw))
        except ValueError:
            return None

    @staticmethod
    def _positive_float(raw: Any) -> float | None:
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            return None
        return float(raw) if raw > 0 else None

    @staticmethod
    def _positive_int(raw: Any) -> int | None:
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            return None
        return int(raw) if raw > 0 else None
