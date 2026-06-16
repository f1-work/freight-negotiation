"""Канал-нейтральная очистка входящего текста: вычитание известного прошлого треда.

Stage 2 двухстадийной очистки (Stage 1 — канал-специфичный `GmailMapper`). Чистые
функции без I/O: на вход — уже очищенный адаптером текст и тела известных прошлых
сообщений треда; на выходе — текст без доказуемых копий прошлого. Политика края —
консервативная: при неуверенности оставляем. Дословный текст клиента не
переписывается — только удаление совпавших блоков.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

DEFAULT_THRESHOLD = 0.9
# Ниже этого числа непробельных символов результат считаем пустым (backstop).
_MIN_KEEP = 1

_QUOTE_PREFIX = re.compile(r"(?m)^\s*>+\s?")
_WHITESPACE = re.compile(r"\s+")
_BLANK_LINE = re.compile(r"\n\s*\n")


def normalize(text: str) -> str:
    """Каноническая форма для сравнения: снять ведущие `>`, схлопнуть пробелы, casefold."""
    without_quote = _QUOTE_PREFIX.sub("", text)
    return _WHITESPACE.sub(" ", without_quote).strip().casefold()


def _blocks(text: str) -> list[str]:
    """Разбить на блоки-абзацы (по пустым строкам)."""
    return [block for block in _BLANK_LINE.split(text) if block.strip()]


def _similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def strip_known_quotes(
    text: str,
    prior_texts: list[str],
    *,
    threshold: float = DEFAULT_THRESHOLD,
) -> str:
    """Удалить из `text` блоки, доказуемо совпадающие с известным прошлым треда.

    Сравнение — на нормализованных блоках-абзацах по `threshold` (на блоках, не на
    отдельных токенах — чтобы законный повтор цены клиентом не срезался). Прошлое
    тоже разбивается на блоки: частичная цитата одного абзаца многоабзацного письма
    иначе сравнивалась бы с письмом целиком и не дотягивала бы до порога. Нет прошлого
    или совпадения → текст остаётся (консервативно). Удаляется только то, что совпало
    с известным прошлым.
    """
    if not text.strip() or not prior_texts:
        return text

    known = [normalize(block) for p in prior_texts if p and p.strip() for block in _blocks(p)]
    if not known:
        return text

    kept = [
        block for block in _blocks(text) if not _matches_known(normalize(block), known, threshold)
    ]
    return "\n\n".join(kept)


def _matches_known(block_norm: str, known: list[str], threshold: float) -> bool:
    if not block_norm:
        return False
    return any(_similarity(block_norm, k) >= threshold for k in known)


def apply_backstop(refined: str, stage1: str) -> str:
    """Если вычитание опустошило непустой текст — откат к Stage-1 (никогда не пусто)."""
    if len(refined.strip()) < _MIN_KEEP and stage1.strip():
        return stage1
    return refined
