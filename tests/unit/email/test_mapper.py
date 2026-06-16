"""GmailMapper: чистка тел (Stage 1) и разбор payload."""

from __future__ import annotations

import base64
from typing import Any

from app.email.gmail.mapper import GmailMapper


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("utf-8")


def test_clean_strips_html_quote_and_disclaimer() -> None:
    mapper = GmailMapper()
    raw = (
        "<div>Здравствуйте, готовы взять груз.</div>"
        "<br>С уважением, Hans"
        "\nFrom: noreply@timocom.com\nцитата предыдущего письма"
        "\nDiese E-Mail und alle angehängten Dateien sind vertraulich."
    )
    cleaned = mapper.clean_incoming_body(raw)
    assert "Здравствуйте, готовы взять груз." in cleaned
    assert "<div>" not in cleaned and "<br>" not in cleaned
    assert "цитата предыдущего письма" not in cleaned
    assert "vertraulich" not in cleaned


def test_clean_empty_returns_empty() -> None:
    assert GmailMapper().clean_incoming_body("") == ""


def test_parse_extracts_fields_and_text() -> None:
    mapper = GmailMapper()
    payload = {
        "id": "msg-1",
        "threadId": "thread-1",
        "internalDate": "1750000000000",
        "payload": {
            "mimeType": "text/plain",
            "headers": [
                {"name": "From", "value": "hans@example.com"},
                {"name": "To", "value": "ops@timocom.com"},
                {"name": "Subject", "value": "Re: оффер"},
                {"name": "Message-Id", "value": "<m1@x>"},
                {"name": "In-Reply-To", "value": "<m0@x>"},
            ],
            "body": {"data": _b64("Беру груз.\nFrom: old\nстарый текст")},
        },
    }
    parsed = mapper.parse(payload)
    assert parsed.gmail_message_id == "msg-1"
    assert parsed.gmail_thread_id == "thread-1"
    assert parsed.from_email == "hans@example.com"
    assert parsed.subject == "Re: оффер"
    assert parsed.in_reply_to == "<m0@x>"
    assert parsed.cleaned_text == "Беру груз."
    assert parsed.raw_payload is payload


def test_parse_prefers_plain_over_html_in_multipart() -> None:
    mapper = GmailMapper()
    payload = {
        "id": "msg-2",
        "threadId": "thread-2",
        "payload": {
            "mimeType": "multipart/alternative",
            "headers": [],
            "parts": [
                {"mimeType": "text/plain", "body": {"data": _b64("plain тело")}},
                {"mimeType": "text/html", "body": {"data": _b64("<p>html тело</p>")}},
            ],
        },
    }
    parsed = mapper.parse(payload)
    assert parsed.cleaned_text == "plain тело"


# --- Stage 1: `>`-срез, line-level аттрибуты, хвост-подпись ---


def test_quote_lines_interleave_stripped_keeping_new_lines() -> None:
    mapper = GmailMapper()
    raw = "Согласен по цене.\n> а у вас транспорт?\nПо срокам уточните.\n> когда грузить?"
    cleaned = mapper.clean_incoming_body(raw)
    assert "Согласен по цене." in cleaned
    assert "По срокам уточните." in cleaned
    assert "транспорт" not in cleaned
    assert "когда грузить" not in cleaned


def test_attribution_line_removed_ru_de_en() -> None:
    mapper = GmailMapper()
    for attribution in (
        "ср, 6 июн. 2026 г. в 14:39, ops <ops@timocom.com> написал(а):",
        "Am 6. Juni 2026 um 14:39 schrieb ops <ops@timocom.com>:",
        "On Mon, 6 Jun 2026 at 14:39, ops <ops@timocom.com> wrote:",
    ):
        raw = f"Беру груз.\n{attribution}\n> процитированный текст"
        cleaned = mapper.clean_incoming_body(raw)
        assert "Беру груз." in cleaned
        assert "процитированный текст" not in cleaned
        assert "wrote" not in cleaned and "schrieb" not in cleaned and "написал" not in cleaned


def test_attribution_lookalike_without_context_keeps_following_payload() -> None:
    """Строка, похожая на аттрибут, но без email/времени — НЕ режет хвост до конца."""
    mapper = GmailMapper()
    raw = "Посмотри, что менеджер wrote:\nитоговая цена 1500 EUR, готов грузить"
    cleaned = mapper.clean_incoming_body(raw)
    assert "1500 EUR, готов грузить" in cleaned


def test_trailing_signature_block_removed_first_paragraph_kept() -> None:
    mapper = GmailMapper()
    raw = (
        "Hello, give me full info about cargo\n\n"
        "Best regards\nAleksejs Kruks\nMobile +371 20000000\n"
        "Skype: aleksejs.k\nEmail: aleksejs@example.com"
    )
    cleaned = mapper.clean_incoming_body(raw)
    assert cleaned == "Hello, give me full info about cargo"


def test_header_block_marker_still_cuts_to_end() -> None:
    mapper = GmailMapper()
    cleaned = mapper.clean_incoming_body("Беру груз.\nFrom: noreply@timocom.com\nстарая цитата")
    assert cleaned == "Беру груз."


# --- from_email (parseaddr, без чистки тела) ---


def test_from_email_parses_name_and_bare_and_missing() -> None:
    mapper = GmailMapper()

    def payload(headers: list[dict[str, str]]) -> dict[str, Any]:
        return {"payload": {"headers": headers}}

    named = payload([{"name": "From", "value": "Hans <hans@x.com>"}])
    bare = payload([{"name": "From", "value": "bare@x.com"}])
    no_from = payload([{"name": "To", "value": "ops@x.com"}])
    assert mapper.from_email(named) == "hans@x.com"
    assert mapper.from_email(bare) == "bare@x.com"
    assert mapper.from_email(no_from) is None
