"""Стартовая проверка прав ботов в супергруппе — warning, не fail-fast.

Права выдаёт человек вручную (операционная предпосылка). Жёсткий fail-fast
мешал бы поднять процесс до выдачи прав, поэтому нехватка прав — это
предупреждение в логах, а не падение. Реальная ошибка всё равно всплывёт в
handler'е: событие не `XACK`нется и переретраится.
"""

from __future__ import annotations

import structlog
from aiogram import Bot
from aiogram.enums import ChatMemberStatus

from app.telegram.clients import MirrorBots

_log = structlog.get_logger(__name__)


async def check_permissions(bots: MirrorBots, chat_id: int) -> None:
    await _check_system(bots.system_raw, chat_id)
    await _check_writer(bots.manager_raw, "manager", chat_id)
    await _check_writer(bots.customer_raw, "customer", chat_id)


async def _check_system(bot: Bot, chat_id: int) -> None:
    try:
        me = await bot.get_me()
        member = await bot.get_chat_member(chat_id, me.id)
    except Exception as exc:
        _log.warning("bot.permissions_check_failed", role="system", error=str(exc))
        return

    if member.status != ChatMemberStatus.ADMINISTRATOR:
        _log.warning("bot.not_admin", role="system", status=member.status)
        return

    if not getattr(member, "can_manage_topics", False):
        _log.warning("bot.missing_right", role="system", right="can_manage_topics")
    if not getattr(member, "can_pin_messages", False):
        _log.warning("bot.missing_right", role="system", right="can_pin_messages")
    if not getattr(member, "can_delete_messages", False):
        # Понадобится для гигиены топиков (добавляется со стороны управления).
        _log.warning("bot.missing_right", role="system", right="can_delete_messages")


async def _check_writer(bot: Bot, role: str, chat_id: int) -> None:
    try:
        me = await bot.get_me()
        member = await bot.get_chat_member(chat_id, me.id)
    except Exception as exc:
        _log.warning("bot.permissions_check_failed", role=role, error=str(exc))
        return

    if member.status in (ChatMemberStatus.LEFT, ChatMemberStatus.KICKED):
        _log.warning("bot.not_in_chat", role=role, status=member.status)
        return

    # Ограниченный участник без права писать — единственный явный «нельзя».
    if member.status == ChatMemberStatus.RESTRICTED and not getattr(
        member, "can_send_messages", False
    ):
        _log.warning("bot.cannot_write", role=role)
