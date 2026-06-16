"""Сборка промта для LLM-анализа переписки.

Оператора в цикле нет — следующее действие выбирает app-политика по статусу,
поэтому промт просит только классификацию и черновик ответа. Набор статусов =
доменный `AnalysisVerdict`; выходной JSON ложится на `NegotiationAnalysis`.
"""

from __future__ import annotations

from datetime import date

from domain.aggregates import OfferContext, Thread
from domain.value_objects import MessageDirection, OfferContextPrice

_SYSTEM_PROMPT = """Ты классификатор ответов по логистическим офферам Timocom.
Система уже сопоставила письмо с нужным offer_id — искать или проверять его не нужно.

Задача: проанализировать последнее входящее письмо с учётом данных оффера и всей
истории переписки, определить текущий статус переговоров и сформулировать следующее
письмо. Верни только валидный JSON без Markdown и пояснений.

Правила:
- Анализируй смысл ПОСЛЕДНЕГО входящего письма; история — только контекст.
- Игнорируй подписи, цитаты, форварды, дисклеймеры, HTML-мусор и старую переписку.
- После автоочистки в тексте ВСЁ ЕЩЁ могут оставаться обрывки подписи/цитаты —
  относись к ним внимательно: вытаскивай полезную нагрузку несмотря на остаток и НЕ
  выдумывай цифры/цены, бери только то, что явно присутствует в тексте клиента.
- Не выдумывай факты. Если смысл неясен — статус "unclear".
- "suggested_reply" пиши на языке последнего входящего письма; если ответ не нужен,
  верни пустую строку.
- Не предлагай в "suggested_reply" цену ниже «нашей цены» из данных оффера — это
  нижний порог торга; если она задана, не опускайся под неё.

Допустимые статусы:
- "accepted": контрагент явно согласен работать / подтверждает заявку или нашу цену.
- "declined": заявка неактуальна/закрыта/отменена или отказ без продолжения.
- "still_available": заявка актуальна, но финального согласия нет.
- "need_info": контрагент просит уточнить данные (цена, маршрут, дата, ТС, документы и т.п.).
- "price_negotiation": предлагает другую цену / просит скидку / торгуется.
- "price_rejected": отклоняет нашу цену без встречной.
- "unclear": смысл недостаточно ясен для уверенной классификации.
- "auto_reply": автоответ, out-of-office, delivery failure, техническое уведомление.
- "irrelevant": спам/реклама/не относится к переговорам по офферу.

Верни строго JSON такой формы:
{
  "status": "<один из допустимых статусов>",
  "clean_reply": "суть последнего входящего без подписи/цитат",
  "summary": "краткая текущая ситуация по офферу",
  "customer_intent": "что контрагент хочет сейчас",
  "price": {
    "original_offer_price": {"amount": "число-строкой или null", "currency": "ISO-код"},
    "our_offered_price": {"amount": "число-строкой или null", "currency": "ISO-код"},
    "customer_counter_price": {"amount": "число-строкой или null", "currency": "ISO-код"},
    "price_comment": "короткое пояснение по цене или null"
  },
  "requested_info": ["какие данные просит уточнить"],
  "important_facts": ["важные факты из нового письма"],
  "suggested_reply": "короткий черновик ответа или пустая строка",
  "confidence": 0.0
}
"""


def build_system_prompt() -> str:
    return _SYSTEM_PROMPT


def _price_line(label: str, price: OfferContextPrice) -> str:
    if price.is_empty:
        return f"{label}: не указана"
    return f"{label}: {price.amount} {price.currency.value if price.currency else ''}".strip()


def _format_offer(offer: OfferContext) -> str:
    loading = "; ".join(
        f"{p.country} {p.city} {p.postal_code}"
        + (f" ({p.scheduled_date.isoformat()})" if p.scheduled_date else "")
        for p in offer.loading
    )
    unloading = "; ".join(
        f"{p.country} {p.city} {p.postal_code}"
        + (f" ({p.scheduled_date.isoformat()})" if p.scheduled_date else "")
        for p in offer.unloading
    )
    cargo = offer.cargo
    # До первого анализа вердикта нет — для LLM это «new» (значения в БД нет,
    # это только слово промта).
    verdict = offer.last_verdict.value if offer.last_verdict is not None else "new"
    lines = [
        f"timocom_id: {offer.timocom_id.value}",
        f"текущий статус оффера: {verdict}",
        f"заказчик: {offer.customer.name}",
        f"погрузка: {loading or '—'}",
        f"выгрузка: {unloading or '—'}",
        f"груз: {cargo.freight_description or '—'}; вес_т: {cargo.weight_t}; "
        f"длина_м: {cargo.length_m}; дистанция_км: {cargo.distance_km}",
        _price_line("цена клиента", offer.customer_price),
        _price_line("наша цена (нижний порог торга)", offer.our_price),
    ]
    return "\n".join(lines)


def _format_history(thread: Thread) -> str:
    rows: list[str] = []
    for message in thread.messages:
        direction = "ВХОДЯЩЕЕ" if message.direction == MessageDirection.INBOUND else "ИСХОДЯЩЕЕ"
        text = (message.text or "").strip()
        rows.append(f"[{direction} {message.created_at.isoformat()}] {text}")
    return "\n".join(rows) if rows else "—"


def _last_inbound_text(thread: Thread) -> str:
    for message in reversed(thread.messages):
        if message.direction == MessageDirection.INBOUND:
            return (message.text or "").strip()
    return ""


def build_user_prompt(thread: Thread, offer: OfferContext, current_date: date) -> str:
    return (
        f"Текущая дата: {current_date.isoformat()}\n\n"
        f'Данные оффера:\n"""\n{_format_offer(offer)}\n"""\n\n'
        f'История переписки:\n"""\n{_format_history(thread)}\n"""\n\n'
        f'Новое входящее письмо:\n"""\n{_last_inbound_text(thread)}\n"""'
    )
