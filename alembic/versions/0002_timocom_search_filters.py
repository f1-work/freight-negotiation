"""timocom search filters

Создаёт таблицу-синглтон ``timocom_search_filters`` (поисковый запрос к бирже
TimoCom в wire-формате), соответствующую ORM-модели
``app/timocom/filters.py``. Единственная строка фиксирована ``CHECK (id = 1)``.

Revision ID: 0002_timocom_search_filters
Revises: 0001_initial
Create Date: 2026-06-16

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0002_timocom_search_filters"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "timocom_search_filters",
        sa.Column("id", sa.SmallInteger(), autoincrement=False, nullable=False),
        sa.Column("filters", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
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
        sa.CheckConstraint("id = 1", name=op.f("ck_timocom_search_filters_id_singleton")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_timocom_search_filters")),
    )


def downgrade() -> None:
    op.drop_table("timocom_search_filters")
