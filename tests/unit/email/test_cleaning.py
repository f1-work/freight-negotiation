"""Stage 2: чистые функции вычитания прошлого треда (cleaning.py)."""

from __future__ import annotations

from app.email.cleaning import apply_backstop, normalize, strip_known_quotes


def test_normalize_strips_quote_prefix_and_casefolds() -> None:
    assert normalize("> Привет,   МИР") == "привет, мир"
    assert normalize(">> a\n>  b") == "a b"


def test_strip_removes_block_matching_known_prior() -> None:
    prior = ["Здравствуйте, готовы предложить груз по маршруту, ждём ответа."]
    text = (
        "Беру груз, подтверждаю.\n\nЗдравствуйте, готовы предложить груз по маршруту, ждём ответа."
    )
    refined = strip_known_quotes(text, prior)
    assert "Беру груз, подтверждаю." in refined
    assert "готовы предложить груз" not in refined


def test_strip_removes_one_block_of_multi_paragraph_prior() -> None:
    """Частичная цитата одного абзаца многоабзацного прошлого вычитается (block-level)."""
    prior = [
        "Здравствуйте! Готовы предложить вам груз по маршруту Берлин-Рим.\n\n"
        "Наша цена 1500 EUR, погрузка во вторник, выгрузка в пятницу.\n\n"
        "С уважением, команда TimoCom."
    ]
    text = "Беру груз, согласен.\n\nНаша цена 1500 EUR, погрузка во вторник, выгрузка в пятницу."
    refined = strip_known_quotes(text, prior)
    assert "Беру груз, согласен." in refined
    assert "1500 EUR" not in refined


def test_strip_conservative_keep_when_no_match() -> None:
    text = "Совсем новый текст клиента про цену 1500."
    refined = strip_known_quotes(text, ["нечто абсолютно иное про погоду"])
    assert refined == text


def test_strip_passthrough_without_prior() -> None:
    text = "Первое письмо в треде, истории нет."
    assert strip_known_quotes(text, []) == text


def test_strip_does_not_drop_clients_own_price_repeat() -> None:
    """Законный повтор короткой строки (цена) не считается копией большого блока."""
    prior = ["Наша цена 1500 EUR, маршрут Берлин-Париж, готовы к погрузке во вторник."]
    text = "1500 EUR ок, берём."
    refined = strip_known_quotes(text, prior)
    assert refined == text


def test_apply_backstop_returns_stage1_when_refined_empty() -> None:
    assert apply_backstop("", "исходный текст") == "исходный текст"
    assert apply_backstop("   ", "исходный текст") == "исходный текст"
    assert apply_backstop("очищено", "исходный") == "очищено"
