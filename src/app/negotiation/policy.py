"""Send-policy: детерминированное решение «слать ли авто-ответ» + ПРИЧИНА невыхода.

Чистая функция без I/O, возвращает `SendDecision` (вместо голого bool — чтобы причина
подавления не терялась). Авто-отправка идёт только для активных переговорных вердиктов
с непустым черновиком и уверенностью не ниже порога. Терминальные (`accepted/declined`)
и служебные (`auto_reply/unclear/irrelevant`) вердикты ответа не порождают. На ВХОДЯЩЕМ
пути дополнительно подавляют ответ (send-time re-check в транзакции persist, ADR-0013):
пауза, взятая во время LLM-вызова (`offer_on_hold`), и устаревание входящего —
пришло более свежее письмо, пока шёл LLM-вызов (`is_latest_inbound`). И на входящем
пути подавляются `HOLD_TRIGGER`-вердикты «нужен менеджер» (`suppress_hold_triggers`,
ADR-0014) — оффер уходит в авто-Hold, ответ не шлём. Ручной ✉️ их не подавляет
(симметрия гейту `on_hold`). Порядок веток фиксирован.
"""

from __future__ import annotations

from enum import StrEnum

from domain.value_objects import AnalysisVerdict


class SendDecision(StrEnum):
    """Решение send-policy: отправлен ответ или конкретная причина невыхода."""

    SENT = "SENT"
    ON_HOLD = "ON_HOLD"  # пауза взята во время LLM-вызова (send-time re-check)
    SUPERSEDED = "SUPERSEDED"  # пока шёл LLM, пришло более свежее входящее
    TERMINAL_STATUS = "TERMINAL_STATUS"
    NO_REPLY_STATUS = "NO_REPLY_STATUS"  # auto_reply / unclear / irrelevant
    NEEDS_MANAGER = "NEEDS_MANAGER"  # hold-trigger на входящем пути (ADR-0014)
    EMPTY_DRAFT = "EMPTY_DRAFT"
    LOW_CONFIDENCE = "LOW_CONFIDENCE"


# Не-терминальные, но и не переговорные — авто-ответ не нужен. IRRELEVANT здесь
# с ADR-0018: вердикт больше не хоронит оффер сам, но и отвечать на спам нечего.
_NO_REPLY_STATUSES = {
    AnalysisVerdict.AUTO_REPLY,
    AnalysisVerdict.UNCLEAR,
    AnalysisVerdict.IRRELEVANT,
}

# Вердикты «нужен менеджер» (ADR-0014). На входящем пути → авто-Hold (в
# `AnalyzeIncomingUseCase`) + явное подавление ответа этого цикла. На ручном ✉️
# НЕ подавляются (симметрия гейту `on_hold`). IRRELEVANT — авто-Hold вместо
# терминального статуса: ошибочную классификацию LLM менеджер снимает с паузы,
# а не хоронит оффер (ADR-0018).
HOLD_TRIGGER = {
    AnalysisVerdict.PRICE_REJECTED,
    AnalysisVerdict.UNCLEAR,
    AnalysisVerdict.NEED_INFO,
    AnalysisVerdict.IRRELEVANT,
}


def should_send_reply(
    *,
    status: AnalysisVerdict,
    suggested_reply: str,
    confidence: float,
    threshold: float,
    offer_on_hold: bool = False,
    is_latest_inbound: bool = True,
    suppress_hold_triggers: bool = False,
) -> SendDecision:
    if offer_on_hold:
        # Пауза — явное действие менеджера, доминирует над автоматическими
        # причинами. До этой ветки доходит только гонка «Hold взят в окне
        # LLM-вызова»: паузу, стоявшую до анализа, отсёк гейт на триггере.
        return SendDecision.ON_HOLD
    if not is_latest_inbound:
        # Пока шёл LLM-вызов, в тред приехало более свежее входящее (другой
        # процесс — приём email). Анализ устаревшего письма сохраняем (знание),
        # но ответ не шлём: email тредит OUTBOUND по последнему входящему, и
        # черновик ушёл бы реплаем на новое письмо клиента. Свежее входящее
        # проанализирует свой собственный триггер.
        return SendDecision.SUPERSEDED
    if status.is_terminal:
        return SendDecision.TERMINAL_STATUS
    if status in _NO_REPLY_STATUSES:
        return SendDecision.NO_REPLY_STATUS
    if suppress_hold_triggers and status in HOLD_TRIGGER:
        # Входящий путь на trigger-статусе: ответ подавляем явно, независимо от
        # того, нарисовал ли LLM черновик (defense in depth, ADR-0014).
        return SendDecision.NEEDS_MANAGER
    if not suggested_reply.strip():
        return SendDecision.EMPTY_DRAFT
    if confidence < threshold:
        return SendDecision.LOW_CONFIDENCE
    return SendDecision.SENT
