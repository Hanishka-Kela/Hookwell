import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    UUID,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class EventStatus(StrEnum):
    PENDING = "PENDING"
    PROCESSED = "PROCESSED"
    DEAD = "DEAD"


class Event(Base):
    __tablename__ = "events"

    __table_args__ = (
        UniqueConstraint(
            "provider",
            "event_id",
            name="uq_events_provider_event_id",
        ),
        CheckConstraint(
            "attempt_count >= 0",
            name="ck_events_attempt_count_non_negative",
        ),
        Index(
            "ix_events_pending_next_attempt_at",
            "next_attempt_at",
            postgresql_where=text("status = 'PENDING'"),
        ),
        CheckConstraint(
            "(status = 'PROCESSED') = (processed_at IS NOT NULL)",
            name="ck_events_processed_at_consistency",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID,
        primary_key=True,
        default=uuid.uuid4,
    )

    provider: Mapped[str] = mapped_column(
        String,
        nullable=False,
    )

    provider_payment_id: Mapped[str | None] = mapped_column(
        String,
        nullable=True,
    )

    event_id: Mapped[str] = mapped_column(
        String,
        nullable=False,
    )

    event_type: Mapped[str] = mapped_column(
        String,
        nullable=False,
    )

    raw_payload: Mapped[bytes] = mapped_column(
        LargeBinary,
        nullable=False,
    )

    status: Mapped[EventStatus] = mapped_column(
        SQLEnum(EventStatus, name="event_status"),
        nullable=False,
        server_default=EventStatus.PENDING.value,
    )

    attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )

    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    last_error: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    event_created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    processed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
