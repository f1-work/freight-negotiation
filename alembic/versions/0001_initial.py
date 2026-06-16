"""initial schema

Revision ID: 0001_initial
Revises:
Create Date: 2026-06-16

Создаёт ENUM-типы и пять таблиц, соответствующих ORM-моделям из
``app/platform/persistence/models.py``:

  - offer_contexts
  - threads
  - messages
  - negotiation_analyses
  - outbox

У каждой таблицы есть row-level audit-колонки ``created_at`` / ``updated_at``
(ADR-0003). Для threads они же служат бизнес-таймстампами, которыми управляет
домен (один набор колонок покрывает обе роли).

После применения миграции ``alembic revision --autogenerate -m verify`` должна
сгенерировать пустую миграцию. Если получилась непустая — этот скрипт и
ORM-модели разошлись; чините расхождение, не коммитьте diff.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "offer_contexts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("timocom_id", sa.String(length=255), nullable=False),
        sa.Column("customer_price", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("our_price", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("loading", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("unloading", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("cargo", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("vehicle_properties", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("customer_name", sa.String(length=255), nullable=False),
        sa.Column("contact_first_name", sa.String(length=255), nullable=False),
        sa.Column("contact_last_name", sa.String(length=255), nullable=False),
        sa.Column("contact_email", sa.String(length=255), nullable=True),
        sa.Column(
            "lifecycle",
            sa.Enum("active", "accepted", "declined", name="offer_lifecycle"),
            server_default="active",
            nullable=False,
        ),
        sa.Column(
            "last_verdict",
            sa.Enum(
                "accepted",
                "declined",
                "still_available",
                "need_info",
                "price_negotiation",
                "price_rejected",
                "unclear",
                "auto_reply",
                "irrelevant",
                name="analysis_verdict",
            ),
            nullable=True,
        ),
        sa.Column("on_hold", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("creation_datetime", sa.DateTime(timezone=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_offer_contexts")),
        sa.UniqueConstraint("timocom_id", name=op.f("uq_offer_contexts_timocom_id")),
    )
    op.create_index(
        "ix_offer_contexts_creation_datetime", "offer_contexts", ["creation_datetime"], unique=False
    )
    op.create_index(
        "ix_offer_contexts_last_verdict", "offer_contexts", ["last_verdict"], unique=False
    )
    op.create_index("ix_offer_contexts_lifecycle", "offer_contexts", ["lifecycle"], unique=False)
    op.create_table(
        "outbox",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.String(length=128), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outbox")),
    )
    op.create_index(
        "ix_outbox_unsent",
        "outbox",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("sent_at IS NULL"),
    )
    op.create_table(
        "threads",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("offer_id", sa.Uuid(), nullable=False),
        sa.Column("external_thread_id", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["offer_id"],
            ["offer_contexts.id"],
            name=op.f("fk_threads_offer_id_offer_contexts"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_threads")),
        sa.UniqueConstraint("external_thread_id", name=op.f("uq_threads_external_thread_id")),
    )
    op.create_index("ix_threads_offer_id", "threads", ["offer_id"], unique=True)
    op.create_table(
        "messages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("thread_id", sa.Uuid(), nullable=False),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column(
            "direction",
            sa.Enum("inbound", "outbound", name="message_direction"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "external_source",
            sa.Enum("telegram", "email", name="message_source"),
            nullable=True,
        ),
        sa.Column("external_message_id", sa.String(length=512), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(external_source IS NULL AND external_message_id IS NULL) "
            "OR (external_source IS NOT NULL AND external_message_id IS NOT NULL)",
            name=op.f("ck_messages_external_ref_pair_consistency"),
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["threads.id"],
            name=op.f("fk_messages_thread_id_threads"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_messages")),
    )
    op.create_index(
        "ix_messages_thread_id_created_at", "messages", ["thread_id", "created_at"], unique=False
    )
    op.create_index(
        "uq_messages_external_ref",
        "messages",
        ["external_source", "external_message_id"],
        unique=True,
        postgresql_where=sa.text("external_source IS NOT NULL AND external_message_id IS NOT NULL"),
    )
    op.create_table(
        "negotiation_analyses",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("thread_id", sa.Uuid(), nullable=False),
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "accepted",
                "declined",
                "still_available",
                "need_info",
                "price_negotiation",
                "price_rejected",
                "unclear",
                "auto_reply",
                "irrelevant",
                name="analysis_verdict",
            ),
            nullable=False,
        ),
        sa.Column("clean_reply", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("customer_intent", sa.Text(), nullable=False),
        sa.Column("price", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("requested_info", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("important_facts", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("suggested_reply", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name=op.f("ck_negotiation_analyses_confidence_range"),
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["messages.id"],
            name=op.f("fk_negotiation_analyses_message_id_messages"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["threads.id"],
            name=op.f("fk_negotiation_analyses_thread_id_threads"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_negotiation_analyses")),
        sa.UniqueConstraint("message_id", name=op.f("uq_negotiation_analyses_message_id")),
    )
    op.create_index(
        "ix_negotiation_analyses_thread_id_created_at",
        "negotiation_analyses",
        ["thread_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_negotiation_analyses_thread_id_created_at", table_name="negotiation_analyses")
    op.drop_table("negotiation_analyses")
    op.drop_index(
        "uq_messages_external_ref",
        table_name="messages",
        postgresql_where=sa.text("external_source IS NOT NULL AND external_message_id IS NOT NULL"),
    )
    op.drop_index("ix_messages_thread_id_created_at", table_name="messages")
    op.drop_table("messages")
    op.drop_index("ix_threads_offer_id", table_name="threads")
    op.drop_table("threads")
    op.drop_index(
        "ix_outbox_unsent", table_name="outbox", postgresql_where=sa.text("sent_at IS NULL")
    )
    op.drop_table("outbox")
    op.drop_index("ix_offer_contexts_lifecycle", table_name="offer_contexts")
    op.drop_index("ix_offer_contexts_last_verdict", table_name="offer_contexts")
    op.drop_index("ix_offer_contexts_creation_datetime", table_name="offer_contexts")
    op.drop_table("offer_contexts")
