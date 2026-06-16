"""Загрузчик корпуса фикстур входящих писем (реалистичные raw-тела для очистки).

Фикстуры — JSON в `tests/fixtures/email/*.json`. Поля:
- `name`: имя кейса;
- `from_email`: отправитель (для гарда self-ingest);
- `raw_body`: декодированное тело письма (как до Stage 1);
- `prior_texts`: тела известных прошлых сообщений треда (для Stage 2);
- `must_keep`: подстроки, которые ОБЯЗАНЫ остаться в финальном тексте;
- `must_not_appear`: подстроки, которых НЕ должно быть в финальном тексте.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "email"


def load_email_fixtures() -> list[dict[str, Any]]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(_FIXTURE_DIR.glob("*.json"))]


def load_email_fixture(name: str) -> dict[str, Any]:
    return json.loads((_FIXTURE_DIR / f"{name}.json").read_text(encoding="utf-8"))
