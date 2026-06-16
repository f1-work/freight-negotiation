"""Fake-бот для тестов зеркала.

Реализует структурный контракт `app.telegram.protocols.BotClient`: записывает
вызовы и отдаёт canned-id (никакой сети). `fail_on` позволяет смоделировать
нехватку прав / флуд — метод поднимает `FakeBotError`, что в handler'е даёт
исключение → событие не `XACK`ается.
"""

from __future__ import annotations

from dataclasses import dataclass, field


class FakeBotError(Exception):
    """Имитация отказа Telegram (нет прав / флуд)."""


@dataclass
class SentMessage:
    message_thread_id: int
    text: str
    reply_markup: object | None = None


@dataclass
class FakeBot:
    name: str = "bot"
    created_topics: list[str] = field(default_factory=list)
    sent: list[SentMessage] = field(default_factory=list)
    pinned: list[tuple[int, int]] = field(default_factory=list)
    edited_topics: list[tuple[int, str]] = field(default_factory=list)
    edited_messages: list[tuple[int, str]] = field(default_factory=list)
    edited_message_markups: list[tuple[int, object | None]] = field(default_factory=list)
    edited_markups: list[tuple[int, object | None]] = field(default_factory=list)
    deleted_topics: list[int] = field(default_factory=list)
    closed_topics: list[int] = field(default_factory=list)
    fail_on: set[str] = field(default_factory=set)
    edit_message_raises: BaseException | None = None
    edit_markup_raises: BaseException | None = None
    edit_topic_raises: BaseException | None = None
    close_topic_raises: BaseException | None = None
    _next_topic_id: int = 1000
    _next_message_id: int = 5000

    def _maybe_fail(self, method: str) -> None:
        if method in self.fail_on:
            raise FakeBotError(f"{self.name}.{method} отказано (нет прав)")

    async def create_forum_topic(self, name: str) -> int:
        self._maybe_fail("create_forum_topic")
        self.created_topics.append(name)
        self._next_topic_id += 1
        return self._next_topic_id

    async def send_message(
        self,
        message_thread_id: int,
        text: str,
        reply_markup: object | None = None,
    ) -> int:
        self._maybe_fail("send_message")
        self.sent.append(SentMessage(message_thread_id, text, reply_markup))
        self._next_message_id += 1
        return self._next_message_id

    async def pin_chat_message(self, message_thread_id: int, message_id: int) -> None:
        self._maybe_fail("pin_chat_message")
        self.pinned.append((message_thread_id, message_id))

    async def edit_forum_topic(self, message_thread_id: int, name: str) -> None:
        self._maybe_fail("edit_forum_topic")
        if self.edit_topic_raises is not None:
            raise self.edit_topic_raises
        self.edited_topics.append((message_thread_id, name))

    async def edit_message_text(
        self,
        message_id: int,
        text: str,
        reply_markup: object | None = None,
    ) -> None:
        self._maybe_fail("edit_message_text")
        if self.edit_message_raises is not None:
            raise self.edit_message_raises
        self.edited_messages.append((message_id, text))
        self.edited_message_markups.append((message_id, reply_markup))

    async def edit_message_reply_markup(
        self,
        message_id: int,
        reply_markup: object | None,
    ) -> None:
        self._maybe_fail("edit_message_reply_markup")
        if self.edit_markup_raises is not None:
            raise self.edit_markup_raises
        self.edited_markups.append((message_id, reply_markup))

    async def delete_forum_topic(self, message_thread_id: int) -> None:
        self._maybe_fail("delete_forum_topic")
        self.deleted_topics.append(message_thread_id)

    async def close_forum_topic(self, message_thread_id: int) -> None:
        self._maybe_fail("close_forum_topic")
        if self.close_topic_raises is not None:
            raise self.close_topic_raises
        self.closed_topics.append(message_thread_id)
