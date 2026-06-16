"""Рендер приветственного письма из `OfferContext` (app-слой ядра).

`welcome_body` рендерит тело первого OUTBOUND-сообщения треда,
`welcome_subject` — стабильную базу темы всей переписки. Шлюз ничего не
достраивает. Правила:
  - язык русский, единый;
  - ЦЕНА не включается ни при каких условиях;
  - строки с пустыми (`None`/пустыми) полями пропускаются;
  - `subject` = ``[{timocom_id}] {статическая тема}``.

Статическая проза (приветствие, вводный абзац, подпись) — здесь, в репозитории.
"""

from __future__ import annotations

from domain.aggregates import OfferContext
from domain.value_objects import RoutePoint

_INTRO = (
    "Спасибо за ваш грузовой оффер на платформе TimoCom — "
    "подтверждаем интерес и готовы обсудить детали."
)
_SIGNATURE = "С уважением,\nкоманда TimoCom"


def welcome_subject(offer: OfferContext, *, static: str) -> str:
    """Стабильная база темы переписки: ``[{timocom_id}] {статическая тема}``."""
    return f"[{offer.timocom_id.value}] {static}"


def welcome_body(offer: OfferContext) -> str:
    blocks: list[str] = [_greeting(offer), _INTRO]

    route = _route_lines(offer)
    if route:
        blocks.append("\n".join(route))

    cargo = _cargo_lines(offer)
    if cargo:
        blocks.append("\n".join(cargo))

    vehicle = _vehicle_lines(offer)
    if vehicle:
        blocks.append("\n".join(vehicle))

    blocks.append(_SIGNATURE)
    return "\n\n".join(block for block in blocks if block)


def _greeting(offer: OfferContext) -> str:
    contact = offer.contact
    name = " ".join(part for part in (contact.first_name, contact.last_name) if part).strip()
    return f"Здравствуйте, {name}!" if name else "Здравствуйте!"


def _format_point(point: RoutePoint) -> str:
    location = ", ".join(part for part in (point.postal_code, point.city, point.country) if part)
    if point.scheduled_date is not None:
        location = f"{location} ({point.scheduled_date.isoformat()})"
    return location


def _route_lines(offer: OfferContext) -> list[str]:
    lines: list[str] = []
    for point in offer.loading:
        lines.append(f"Погрузка: {_format_point(point)}")
    for point in offer.unloading:
        lines.append(f"Выгрузка: {_format_point(point)}")
    return lines


def _cargo_lines(offer: OfferContext) -> list[str]:
    cargo = offer.cargo
    lines: list[str] = []
    if cargo.freight_description:
        lines.append(f"Груз: {cargo.freight_description}")
    if cargo.length_m is not None:
        lines.append(f"Длина: {cargo.length_m} м")
    if cargo.weight_t is not None:
        lines.append(f"Вес: {cargo.weight_t} т")
    if cargo.distance_km is not None:
        lines.append(f"Расстояние: {cargo.distance_km} км")
    return lines


def _vehicle_lines(offer: OfferContext) -> list[str]:
    vp = offer.vehicle_properties
    lines: list[str] = []
    if vp.body:
        lines.append("Кузов: " + ", ".join(item.value for item in vp.body))
    if vp.type:
        lines.append("Тип ТС: " + ", ".join(item.value for item in vp.type))
    if vp.swap_body:
        lines.append("Сменный кузов: " + ", ".join(item.value for item in vp.swap_body))
    if vp.equipment:
        lines.append("Оснащение: " + ", ".join(item.value for item in vp.equipment))
    return lines
