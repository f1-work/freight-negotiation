from __future__ import annotations

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

# Предсказуемые имена для индексов, unique/check/foreign-key констрейнтов и
# первичных ключей. Alembic использует эти шаблоны в автогенерируемых
# миграциях; без convention имена становятся implementation-defined,
# меняются между ревизиями и ломают ручной SQL (ADR-0001).
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
