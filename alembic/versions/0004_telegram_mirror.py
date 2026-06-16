"""telegram mirror: telegram_links + telegram_message_links

Revision ID: 0004_telegram_mirror
Revises: 0003_gmail_inbound_raw
Create Date: 2026-06-16

Две инфраструктурные таблицы зеркала переговоров в Telegram (НЕ доменные
агрегаты, домен о них не знает; пишут только handler'ы контекста):

  - telegram_links          — «тред ↔ форумный топик ↔ карточка»
                              (ключ thread_id, FK→threads CASCADE)
  - telegram_message_links  — «доменное сообщение ↔ сообщение в топике»
                              (ключ message_id, FK→messages CASCADE)

Каскады в пределах владельцев поддерживают dev-очистку: удаление треда сносит
его topic-link и (через messages) message-link'и. Каскада offer→thread НЕТ
(RESTRICT остаётся намеренным DDD-гардом между агрегатами).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0004_telegram_mirror"
down_revision: str | None = "0003_gmail_inbound_raw"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "telegram_links",
        sa.Column("thread_id", sa.Uuid(), nullable=False),
        sa.Column("offer_id", sa.Uuid(), nullable=False),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("message_thread_id", sa.BigInteger(), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("card_message_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["threads.id"],
            name=op.f("fk_telegram_links_thread_id_threads"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("thread_id", name=op.f("pk_telegram_links")),
    )
    op.create_table(
        "telegram_message_links",
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("message_thread_id", sa.BigInteger(), nullable=False),
        sa.Column("topic_message_id", sa.BigInteger(), nullable=False),
        sa.Column("sender_bot", sa.String(length=16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "sender_bot IN ('manager', 'customer')",
            name=op.f("ck_telegram_message_links_sender_bot_known"),
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["messages.id"],
            name=op.f("fk_telegram_message_links_message_id_messages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("message_id", name=op.f("pk_telegram_message_links")),
    )


def downgrade() -> None:
    op.drop_table("telegram_message_links")
    op.drop_table("telegram_links")
