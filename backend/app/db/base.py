"""Declarative base and shared column types."""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import DateTime, func
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.core.ids import uuid7


class Base(DeclarativeBase):
    pass


def pk_column() -> Mapped[uuid.UUID]:
    """UUIDv7 primary key, generated in Python so the id is known before the flush."""
    return mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid7)


def fk_column(target: str, **kw) -> Mapped[uuid.UUID]:
    from sqlalchemy import ForeignKey

    return mapped_column(PGUUID(as_uuid=True), ForeignKey(target, ondelete="CASCADE"), **kw)


def created_at_column() -> Mapped[dt.datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


def utcnow() -> dt.datetime:
    """Timezone-aware UTC. Naive datetimes have caused enough incidents."""
    return dt.datetime.now(dt.UTC)
