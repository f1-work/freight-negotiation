"""Гигиена топиков: решение об удалении + обработчик.

Чистый unit без сети: подменяем aiogram `Message` лёгким фейком (читаются только
`chat.id`, `message_thread_id`, `from_user.id` и сервис-поля + async `delete`).
"""

from __future__ import annotations

from dataclasses import dataclass

from app.telegram.updates import TopicHygiene

CHAT_ID = -1001234567890
OUR_BOT_IDS = {100, 200, 300}  # system / manager / customer
TOPIC_ID = 777


@dataclass
class FakeChat:
    id: int


@dataclass
class FakeUser:
    id: int


@dataclass
class FakeMessage:
    chat: FakeChat
    message_thread_id: int | None
    from_user: FakeUser | None = None
    text: str | None = None
    forum_topic_edited: object | None = None
    pinned_message: object | None = None
    deleted: bool = False
    fail_delete: bool = False

    async def delete(self) -> None:
        if self.fail_delete:
            raise RuntimeError("not enough rights")
        self.deleted = True


def _hygiene() -> TopicHygiene:
    # session_factory не нужен этим тестам: сообщения без текста → ценовой путь
    # не запускается (см. on_message → _maybe_apply_price).
    return TopicHygiene(CHAT_ID, OUR_BOT_IDS, None)  # type: ignore[arg-type]


def _msg(**over: object) -> FakeMessage:
    base: dict[str, object] = {
        "chat": FakeChat(CHAT_ID),
        "message_thread_id": TOPIC_ID,
        "from_user": FakeUser(999),  # посторонний по умолчанию
    }
    base.update(over)
    return FakeMessage(**base)  # type: ignore[arg-type]


def test_foreign_user_message_in_topic_is_deleted() -> None:
    assert _hygiene().should_delete(_msg()) is True


def test_our_bot_message_is_kept() -> None:
    assert _hygiene().should_delete(_msg(from_user=FakeUser(200))) is False


def test_message_outside_our_chat_is_ignored() -> None:
    assert _hygiene().should_delete(_msg(chat=FakeChat(-100999))) is False


def test_non_topic_message_is_ignored() -> None:
    assert _hygiene().should_delete(_msg(message_thread_id=None)) is False


def test_forum_service_message_is_deleted_even_from_our_bot() -> None:
    # Сервис-сообщение «заголовок изменён» от нашего же system-бота — это шум.
    msg = _msg(from_user=FakeUser(100), forum_topic_edited=object())
    assert _hygiene().should_delete(msg) is True


async def test_on_message_deletes_foreign() -> None:
    msg = _msg()
    await _hygiene().on_message(msg)  # type: ignore[arg-type]
    assert msg.deleted is True


async def test_on_message_keeps_our_bot() -> None:
    msg = _msg(from_user=FakeUser(300))
    await _hygiene().on_message(msg)  # type: ignore[arg-type]
    assert msg.deleted is False


async def test_on_message_swallows_delete_error() -> None:
    # Нет права удалять → warning, без исключения наверх (процесс жив).
    msg = _msg(fail_delete=True)
    await _hygiene().on_message(msg)  # type: ignore[arg-type]
    assert msg.deleted is False
