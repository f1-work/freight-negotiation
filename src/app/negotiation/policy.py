"""Send-policy: детерминированное решение «слать ли авто-ответ» + ПРИЧИНА невыхода.

Чистая функция без I/O, возвращает `SendDecision` (вместо голого bool — чтобы причина
подавления не терялась). Авто-отправка идёт только для активных переговорных вердиктов
с непустым черновиком и уверенностью не ниже порога. Терминальные (`accepted/declined`)
и служебные (`auto_reply/unclear/irrelevant`) вердикты ответа не порождают. На ВХОДЯЩЕМ
пути дополнительно подавляет ответ пауза, взятая во время LLM-вызова (`offer_on_hold` —
send-time re-check, ADR-0013). Порядок веток фиксирован.
"""

from __future__ import annotations

from enum import StrEnum

from domain.value_objects import AnalysisVerdict


class SendDecision(StrEnum):
    """Решение send-policy: отправлен ответ или конкретная причина невыхода."""

    SENT = "SENT"
    ON_HOLD = "ON_HOLD"  # пауза взята во время LLM-вызова (send-time re-check)
    TERMINAL_STATUS = "TERMINAL_STATUS"
    NO_REPLY_STATUS = "NO_REPLY_STATUS"  # auto_reply / unclear / irrelevant
    EMPTY_DRAFT = "EMPTY_DRAFT"
    LOW_CONFIDENCE = "LOW_CONFIDENCE"


# Не-терминальные, но и не переговорные — авто-ответ не нужен. IRRELEVANT здесь
# с ADR-0018: вердикт больше не хоронит оффер сам, но и отвечать на спам нечего.
_NO_REPLY_STATUSES = {
    AnalysisVerdict.AUTO_REPLY,
    AnalysisVerdict.UNCLEAR,
    AnalysisVerdict.IRRELEVANT,
}


def should_send_reply(
    *,
    status: AnalysisVerdict,
    suggested_reply: str,
    confidence: float,
    threshold: float,
    offer_on_hold: bool = False,
) -> SendDecision:
    if offer_on_hold:
        # Пауза — явное действие менеджера, доминирует над автоматическими
        # причинами. До этой ветки доходит только гонка «Hold взят в окне
        # LLM-вызова»: паузу, стоявшую до анализа, отсёк гейт на триггере.
        return SendDecision.ON_HOLD
    if status.is_terminal:
        return SendDecision.TERMINAL_STATUS
    if status in _NO_REPLY_STATUSES:
        return SendDecision.NO_REPLY_STATUS
    if not suggested_reply.strip():
        return SendDecision.EMPTY_DRAFT
    if confidence < threshold:
        return SendDecision.LOW_CONFIDENCE
    return SendDecision.SENT
