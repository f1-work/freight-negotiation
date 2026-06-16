"""Чистый рендер заголовка топика и HTML-карточки оффера (без I/O).

Источник всех полей — агрегат `OfferContext` (read-only). `parse_mode=HTML`
у бота `system`, поэтому пользовательские значения экранируются
`html.escape`. Пустые поля → `—`; блоки «Транспорт»/«Груз» опускаются
целиком при отсутствии данных. Ряд интерактивных кнопок карточки добавляется
со стороны управления.
"""

from __future__ import annotations

import html
from datetime import date

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from domain.aggregates import OfferContext
from domain.value_objects import (
    AnalysisVerdict,
    OfferContextPrice,
    OfferId,
    OfferLifecycle,
    RoutePoint,
)

DASH = "—"

# callback_data ряда управления карточкой: "<action>:<offer_id>". Резолв оффера —
# по offer_id (тред 1:1 оффер), парсинг — в app/telegram/updates.py (ADR-0015).
HOLD_ACTION = "hold"
MANUAL_ACTION = "manual"
ACCEPT_ACTION = "accept"
DECLINE_ACTION = "decline"

# Отображение двух осей состояния (ADR-0018): терминальный lifecycle
# перекрывает вердикт; нет ни того, ни другого — оффер «новый».
NEW_EMOJI = "🆕"
NEW_LABEL = "новый"

LIFECYCLE_EMOJI: dict[OfferLifecycle, str] = {
    OfferLifecycle.ACTIVE: "🟢",  # в заголовок не попадает (см. display_status)
    OfferLifecycle.ACCEPTED: "✅",
    OfferLifecycle.DECLINED: "❌",
}

LIFECYCLE_LABEL: dict[OfferLifecycle, str] = {
    OfferLifecycle.ACTIVE: "в работе",
    OfferLifecycle.ACCEPTED: "принято",
    OfferLifecycle.DECLINED: "отказ",
}

# 9 вердиктов → 8 эмодзи (price_negotiation и need_info делят 💬).
VERDICT_EMOJI: dict[AnalysisVerdict, str] = {
    AnalysisVerdict.PRICE_NEGOTIATION: "💬",
    AnalysisVerdict.NEED_INFO: "💬",
    AnalysisVerdict.UNCLEAR: "❓",
    AnalysisVerdict.AUTO_REPLY: "📭",
    AnalysisVerdict.STILL_AVAILABLE: "🟡",
    AnalysisVerdict.PRICE_REJECTED: "🔴",
    AnalysisVerdict.ACCEPTED: "✅",
    AnalysisVerdict.DECLINED: "❌",
    AnalysisVerdict.IRRELEVANT: "🚫",
}

# Русские метки вердиктов для заголовка топика. Инвариант: price_negotiation ≠
# need_info (общий эмодзи 💬) — метки обязаны различаться.
VERDICT_LABEL: dict[AnalysisVerdict, str] = {
    AnalysisVerdict.PRICE_NEGOTIATION: "торг",
    AnalysisVerdict.NEED_INFO: "уточнение",
    AnalysisVerdict.UNCLEAR: "неясно",
    AnalysisVerdict.AUTO_REPLY: "автоответ",
    AnalysisVerdict.STILL_AVAILABLE: "актуально",
    AnalysisVerdict.PRICE_REJECTED: "цена отклонена",
    AnalysisVerdict.ACCEPTED: "принято",
    AnalysisVerdict.DECLINED: "отказ",
    AnalysisVerdict.IRRELEVANT: "нерелевантно",
}

# Лимит имени форумного топика в Telegram.
TITLE_MAX_LEN = 128


def lifecycle_label(lifecycle: OfferLifecycle) -> str:
    return LIFECYCLE_LABEL[lifecycle]


def verdict_label(verdict: AnalysisVerdict | None) -> str:
    """Метка вердикта; None (анализов ещё не было) — «новый»."""
    return VERDICT_LABEL[verdict] if verdict is not None else NEW_LABEL


def display_status(offer: OfferContext) -> tuple[str, str]:
    """Пара (эмодзи, метка) состояния оффера для заголовка топика.

    Терминальный lifecycle перекрывает вердикт (завершённый оффер показывает
    вердикт менеджера, а не классификацию последнего письма); активный без
    вердикта — «новый».
    """
    if offer.lifecycle.is_terminal:
        return LIFECYCLE_EMOJI[offer.lifecycle], LIFECYCLE_LABEL[offer.lifecycle]
    if offer.last_verdict is None:
        return NEW_EMOJI, NEW_LABEL
    return VERDICT_EMOJI[offer.last_verdict], VERDICT_LABEL[offer.last_verdict]


def _short_id(offer_id: OfferId) -> str:
    """Последние 4 hex-символа UUID оффера."""
    return str(offer_id)[-4:]


def build_topic_title(offer: OfferContext) -> str:
    """Заголовок топика: `{эмодзи} ({метка}) {клиент} · #{короткий id}` (plain text).

    Состояние берётся из `display_status` (две оси, ADR-0018). Длинное имя
    клиента усекается так, чтобы итоговый заголовок укладывался в лимит
    Telegram (TITLE_MAX_LEN); служебные части сохраняются целиком.
    """
    emoji, label = display_status(offer)
    prefix = f"{emoji} ({label}) "
    suffix = f" · #{_short_id(offer.id)}"
    budget = TITLE_MAX_LEN - len(prefix) - len(suffix)
    name = offer.customer.name
    if budget <= 0:
        name = ""
    elif len(name) > budget:
        name = name[: max(0, budget - 1)].rstrip() + "…"
    return f"{prefix}{name}{suffix}"


# ---------------------------------------------------------------------------
# Карточка
# ---------------------------------------------------------------------------


def _esc(value: str) -> str:
    return html.escape(value)


def _fmt_date(value: date | None) -> str:
    return value.strftime("%d.%m.%Y") if value is not None else DASH


def _fmt_point(point: RoutePoint) -> str:
    return _esc(f"{point.city}, {point.country} ({point.postal_code})")


def _fmt_price(price: OfferContextPrice) -> str:
    if price.is_empty or price.amount is None or price.currency is None:
        return DASH
    return _esc(f"{price.amount} {price.currency.value}")


def _route_block(offer: OfferContext) -> list[str]:
    src = offer.loading[0]
    dst = offer.unloading[0]
    return [
        "📍 <b>Маршрут</b>",
        f"  {_fmt_point(src)} → {_fmt_point(dst)}",
        f"  Погрузка: {_fmt_date(src.scheduled_date)}"
        f"  ·  Разгрузка: {_fmt_date(dst.scheduled_date)}",
    ]


def _transport_block(offer: OfferContext) -> list[str]:
    vp = offer.vehicle_properties
    length = offer.cargo.length_m
    if not vp.body and not vp.type and length is None:
        return []

    parts: list[str] = []
    if vp.body:
        parts.append(", ".join(b.value for b in vp.body))
    if vp.type:
        parts.append(", ".join(t.value for t in vp.type))
    if length is not None:
        parts.append(f"{length} м")
    return ["🚛 <b>Транспорт</b>", f"  {_esc(' · '.join(parts))}"]


def _cargo_block(offer: OfferContext) -> list[str]:
    cargo = offer.cargo
    if cargo.freight_description is None and cargo.weight_t is None and cargo.distance_km is None:
        return []

    parts: list[str] = []
    if cargo.freight_description:
        parts.append(_esc(cargo.freight_description))
    if cargo.weight_t is not None:
        parts.append(f"~{cargo.weight_t} т")
    if cargo.distance_km is not None:
        parts.append(f"~{cargo.distance_km} км")
    return ["📦 <b>Груз</b>", f"  {' · '.join(parts)}"]


def _contact_block(offer: OfferContext) -> list[str]:
    c = offer.contact
    name = _esc(f"{c.first_name} {c.last_name}")
    tail = f" · {_esc(c.email)}" if c.email else ""
    return ["👤 <b>Контакт</b>", f"  {name}{tail}"]


def build_offer_controls_markup(
    offer: OfferContext,
    *,
    manual_pending: bool = False,
) -> InlineKeyboardMarkup:
    """Ряд кнопок управления на карточке: ``[✅][❌][⏸/▶][✉️]`` (ADR-0015).

    ✅ — принять (ACCEPTED), ❌ — отклонить (DECLINED); оба слева от Hold и
    **скрыты** после завершения переговоров (`offer.lifecycle.is_terminal`) —
    защита от стейл-флипа (ADR-0014). ⏸ — поставить на паузу, ▶ — снять (по
    `offer.on_hold`). ✉️ — ручной запуск анализа (ADR-0013); `manual_pending`
    подменяет его на ⏳ на время полёта.
    """
    hold_icon = "▶️" if offer.on_hold else "⏸️"
    manual_icon = "⏳" if manual_pending else "✉️"
    offer_id = str(offer.id.value)
    row: list[InlineKeyboardButton] = []
    if not offer.lifecycle.is_terminal:
        row += [
            InlineKeyboardButton(text="✅", callback_data=f"{ACCEPT_ACTION}:{offer_id}"),
            InlineKeyboardButton(text="❌", callback_data=f"{DECLINE_ACTION}:{offer_id}"),
        ]
    row += [
        InlineKeyboardButton(text=hold_icon, callback_data=f"{HOLD_ACTION}:{offer_id}"),
        InlineKeyboardButton(text=manual_icon, callback_data=f"{MANUAL_ACTION}:{offer_id}"),
    ]
    return InlineKeyboardMarkup(inline_keyboard=[row])


def render_offer_card(offer: OfferContext) -> str:
    lines: list[str] = [
        f"📦 <b>{_esc(offer.customer.name)}</b>  ·  #{_short_id(offer.id)}",
        "",
        *_route_block(offer),
    ]

    transport = _transport_block(offer)
    if transport:
        lines += ["", *transport]

    cargo = _cargo_block(offer)
    if cargo:
        lines += ["", *cargo]

    lines += [
        "",
        f"💶 Запрос клиента: {_fmt_price(offer.customer_price)}",
        f"🤝 Наша цена: {_fmt_price(offer.our_price)}",
        "",
        *_contact_block(offer),
        "",
        f"🔗 timocom: {_esc(offer.timocom_id.value)}",
    ]
    return "\n".join(lines)
