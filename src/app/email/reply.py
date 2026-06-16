"""Рендер темы письма-ответа (app-слой ядра).

Тема ответа считается от СТАБИЛЬНОЙ базы (тема welcome), а не от темы
предыдущего письма — иначе при длинной переписке копится хвост
``Re: Re: Re:``. Перед добавлением ровно одного ``Re: `` существующие
ведущие префиксы ``Re:``/``RE:``/``Re[N]:`` срезаются.
"""

from __future__ import annotations

import re

# Ведущий префикс ответа: Re:, RE:, Re[2]: (регистронезависимо), с хвостовыми пробелами.
_RE_PREFIX = re.compile(r"^re(?:\[\d+\])?:\s*", re.IGNORECASE)


def reply_subject(base_subject: str) -> str:
    """``Re: <нормализованная база>`` — ровно один префикс ``Re:``."""
    base = base_subject.strip()
    while True:
        stripped = _RE_PREFIX.sub("", base, count=1).strip()
        if stripped == base:
            break
        base = stripped
    return f"Re: {base}"
