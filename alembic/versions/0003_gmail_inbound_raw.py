"""gmail inbound raw

Создаёт таблицу ``gmail_inbound_raw`` (сырые входящие письма Gmail: raw + cleaned,
для replay/аудита), соответствующую ORM-модели ``app/email/raw_store.py``. Это НЕ
доменная таблица — домен хранит только cleaned-текст в ``messages.text``.

Revision ID: 0003_gmail_inbound_raw
Revises: 0002_timocom_search_filters
Create Date: 2026-06-16

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0003_gmail_inbound_raw"
down_revision: str | None = "0002_timocom_search_filters"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "gmail_inbound_raw",
        sa.Column("external_message_id", sa.String(length=512), nullable=False),
        sa.Column("gmail_thread_id", sa.String(length=255), nullable=False),
        sa.Column("raw_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("cleaned_text", sa.Text(), nullable=False),
        sa.Column("message_id_header", sa.String(length=512), nullable=True),
        sa.Column(
            "fetched_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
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
        sa.PrimaryKeyConstraint("external_message_id", name=op.f("pk_gmail_inbound_raw")),
    )
    op.create_index(
        "ix_gmail_inbound_raw_gmail_thread_id",
        "gmail_inbound_raw",
        ["gmail_thread_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_gmail_inbound_raw_gmail_thread_id", table_name="gmail_inbound_raw")
    op.drop_table("gmail_inbound_raw")
