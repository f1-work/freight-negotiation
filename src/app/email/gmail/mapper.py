"""`GmailMapper` — Gmail payload → очищенный текст + метаданные.

Чистка тел (HTML, цитаты, многоязычные служебные заголовки `From:/Von:/От:`,
дисклеймеры) — Stage 1 двухстадийной очистки. Результат — `ParsedEmail` с
raw_payload (для replay), cleaned-текстом и заголовками. Регэксп-чистка
необратима, поэтому raw сохраняется отдельно (см. `GmailRawStore`).
"""

from __future__ import annotations

import base64
import html
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parseaddr
from typing import Any

# Высокоточные заголовочные блоки форварда — обрезаем по самому раннему (срез до конца).
# Это НЕ строки-аттрибуты: такие блоки в живой прозе клиента не встречаются.
_REPLY_MARKERS = [
    r"\n-{2,}\n",
    r"\n_{2,}\n",
    r"\nFrom:\s.*",
    r"\nSent:\s.*",
    r"\nTo:\s.*",
    r"\nCc:\s.*",
    r"\nSubject:\s.*",
    r"\nDate:\s.*",
    r"\nОт:\s.*",
    r"\nКому:\s.*",
    r"\nКопия:\s.*",
    r"\nТема:\s.*",
    r"\nДата:\s.*",
    r"\nVon:\s.*",
    r"\nGesendet:\s.*",
    r"\nAn:\s.*",
    r"\nBetreff:\s.*",
    r"\n-----Original Message-----\s*",
    r"\nACHTUNG: Diese E-Mail stammt von einem externen Absender.*",
    r"\nDiese E-Mail und alle angehängten Dateien sind vertraulich.*",
]

# Строка-аттрибут цитаты (рус/нем/англ): содержит глагол-аттрибут («wrote/schrieb/
# написал(а)…»), заканчивается на «:» И содержит контекст Gmail-аттрибута (email в <>
# или время HH:MM). Контекст-условие отсекает обычную прозу клиента вроде «как я уже
# писал:». Удаляется ТОЛЬКО сама строка (line-level), без среза до конца; срез до конца —
# только в Stage 2 при кросс-валидации (см. cleaning.py). Покрывает оба порядка слов:
# рус/англ «… написал(а):»/«… wrote:» и нем «… schrieb Имя <email>:».
_ATTRIBUTION_VERBS = re.compile(
    r"\b(?:wrote|schrieb|écrit|escribió|написал|написала|писал|писала)\b", re.IGNORECASE
)
_ATTRIBUTION_CONTEXT = re.compile(r"<[^>]+@[^>]+>|\b\d{1,2}:\d{2}\b")

# Хвостовой контакт-блок подписи: маркер-прощание и «лёгкие» контакт-строки.
_SIGNOFF = re.compile(
    r"^\s*(?:best\s+regards|kind\s+regards|warm\s+regards|best\s+wishes|regards|sincerely|"
    r"cheers|thanks(?:\s*(?:&|and)\s*regards)?|thank\s+you|"
    r"mit\s+freundlichen\s+gr(?:ü|ue)ssen|с\s+уважением)\b",
    re.IGNORECASE,
)
_CONTACT_LINE = re.compile(
    r"@|https?://|www\.|skype|\bemail\b|\bmob(?:ile)?\b|\btel\b|\bphone\b|\bfax\b|"
    r"\+?\d[\d\s()\-]{6,}\d",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ParsedEmail:
    gmail_message_id: str
    gmail_thread_id: str
    cleaned_text: str
    sent_at: datetime
    from_email: str | None
    to_email: str | None
    subject: str | None
    message_id_header: str | None
    in_reply_to: str | None
    raw_payload: dict[str, Any]


class GmailMapper:
    def parse(self, message_payload: dict[str, Any]) -> ParsedEmail:
        payload = message_payload.get("payload", {})
        headers = self._build_header_map(payload.get("headers", []))
        return ParsedEmail(
            gmail_message_id=message_payload.get("id", ""),
            gmail_thread_id=message_payload.get("threadId", ""),
            cleaned_text=self.extract_body_text(payload),
            sent_at=self._internal_date(message_payload.get("internalDate")),
            from_email=headers.get("from"),
            to_email=headers.get("to"),
            subject=headers.get("subject"),
            message_id_header=headers.get("message-id"),
            in_reply_to=headers.get("in-reply-to"),
            raw_payload=message_payload,
        )

    def extract_body_text(self, payload: dict[str, Any]) -> str:
        plain = self._extract_mime_part(payload, "text/plain")
        if plain:
            return self.clean_incoming_body(plain)
        html_text = self._extract_mime_part(payload, "text/html")
        if html_text:
            return self.clean_incoming_body(html_text)
        return ""

    def clean_incoming_body(self, text: str) -> str:
        if not text:
            return ""

        cleaned = html.unescape(text)
        cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")

        cleaned = re.sub(r"<br\s*/?>", "\n", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"</div\s*>", "\n", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"</p\s*>", "\n", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"<[^>]+>", "", cleaned)

        # Высокоточные заголовочные блоки форварда → срез до конца по самому раннему.
        cut_position: int | None = None
        for marker in _REPLY_MARKERS:
            match = re.search(marker, cleaned, flags=re.IGNORECASE)
            if match:
                pos = match.start()
                cut_position = pos if cut_position is None else min(cut_position, pos)
        if cut_position is not None:
            cleaned = cleaned[:cut_position]

        # Построчно: строки-цитаты `>` и строки-аттрибуты (line-level, без среза до конца).
        cleaned = self._strip_quote_and_attribution_lines(cleaned)
        # Консервативно: хвостовой контакт-блок подписи (первый абзац не трогаем).
        cleaned = self._strip_trailing_signature(cleaned)

        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
        cleaned = re.sub(r"[ \t]+", " ", cleaned)
        return cleaned.strip()

    def from_email(self, message_payload: dict[str, Any]) -> str | None:
        """Адрес отправителя из заголовка `From` без чистки тела (для гарда self-ingest)."""
        headers = self._build_header_map(message_payload.get("payload", {}).get("headers", []))
        raw_from = headers.get("from")
        if not raw_from:
            return None
        _, addr = parseaddr(raw_from)
        return addr or None

    def _strip_quote_and_attribution_lines(self, text: str) -> str:
        kept: list[str] = []
        for line in text.split("\n"):
            if line.lstrip().startswith(">"):
                continue  # строка-цитата
            if self._is_attribution_line(line):
                continue  # строка-аттрибут — удаляем только саму строку
            kept.append(line)
        return "\n".join(kept)

    @staticmethod
    def _is_attribution_line(line: str) -> bool:
        stripped = line.strip()
        if not stripped.endswith(":"):
            return False
        if not _ATTRIBUTION_VERBS.search(stripped):
            return False
        return bool(_ATTRIBUTION_CONTEXT.search(stripped))

    def _strip_trailing_signature(self, text: str) -> str:
        lines = text.split("\n")
        first_content = next((i for i, ln in enumerate(lines) if ln.strip()), None)
        if first_content is None:
            return text

        # 1) Срез по хвостовому прощанию, если всё после него — «лёгкое» (контакт/короткое).
        for i in range(len(lines) - 1, first_content, -1):
            if _SIGNOFF.match(lines[i]):
                tail = lines[i + 1 :]
                if all((not t.strip()) or self._is_light_line(t) for t in tail):
                    return "\n".join(lines[:i])
                break

        # 2) Без прощания — режем ТОЛЬКО хвостовые явные контакт-строки (email/тел/skype/url),
        #    стоп на первой иной строке. Голые короткие строки тут не трогаем (конс-keep).
        cut = len(lines)
        for i in range(len(lines) - 1, first_content, -1):
            if not lines[i].strip() or _CONTACT_LINE.search(lines[i]):
                cut = i
                continue
            break
        return "\n".join(lines[:cut])

    @staticmethod
    def _is_light_line(line: str) -> bool:
        """Контакт-строка или короткая строка (имя/лейбл) без признаков предложения."""
        if _CONTACT_LINE.search(line):
            return True
        stripped = line.strip()
        return len(stripped.split()) <= 3 and not stripped.endswith((".", "!", "?"))

    def _build_header_map(self, headers: list[dict[str, str]]) -> dict[str, str]:
        return {h["name"].lower(): h["value"] for h in headers if h.get("name") and h.get("value")}

    def _extract_mime_part(self, payload: dict[str, Any], mime_type: str) -> str:
        if payload.get("mimeType") == mime_type:
            data = payload.get("body", {}).get("data", "")
            if data:
                return self._decode_base64(data)
        for part in payload.get("parts", []) or []:
            result = self._extract_mime_part(part, mime_type)
            if result:
                return result
        return ""

    def _decode_base64(self, data: str) -> str:
        if not data:
            return ""
        padded = data + "=" * (-len(data) % 4)
        try:
            return base64.urlsafe_b64decode(padded.encode("utf-8")).decode(
                "utf-8", errors="replace"
            )
        except Exception:
            return ""

    def _internal_date(self, raw: str | None) -> datetime:
        if raw:
            try:
                return datetime.fromtimestamp(int(raw) / 1000, tz=UTC)
            except (ValueError, OverflowError):
                pass
        return datetime.now(tz=UTC)
