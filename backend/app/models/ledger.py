import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    UUID,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class Direction(StrEnum):
    DEBIT = "DEBIT"
    CREDIT = "CREDIT"


class LedgerTransaction(Base):
    __tablename__ = "ledger_transactions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID,
        primary_key=True,
        default=uuid.uuid4,
    )

    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID,
        ForeignKey("events.id"),
        unique=True,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class LedgerEntry(Base):
    __tablename__ = "ledger_entries"

    __table_args__ = (
        CheckConstraint(
            "amount > 0",
            name="ck_ledger_amount_positive",
        ),
        UniqueConstraint(
            "transaction_id",
            "direction",
            name="uq_ledger_transaction_direction",
        ),
        CheckConstraint(
            "account IN ('cash', 'merchant_payable')",
            name="ck_ledger_valid_account",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID,
        primary_key=True,
        default=uuid.uuid4,
    )

    transaction_id: Mapped[uuid.UUID] = mapped_column(
        UUID,
        ForeignKey("ledger_transactions.id"),
        nullable=False,
    )

    account: Mapped[str] = mapped_column(
        String,
        nullable=False,
    )

    direction: Mapped[Direction] = mapped_column(
        SQLEnum(Direction, name="ledger_direction"),
        nullable=False,
    )

    amount: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
