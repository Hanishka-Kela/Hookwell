import json

from sqlalchemy.orm import Session

from app.models.event import Event
from app.models.ledger import (
    Direction,
    LedgerEntry,
    LedgerTransaction,
)

MAX_AMOUNT = 2**63 - 1


class PermanentProcessingError(Exception):
    pass


def post_ledger_entries(
    session: Session,
    event: Event,
) -> None:
    try:
        payload = json.loads(event.raw_payload)
    except (ValueError, RecursionError):
        raise PermanentProcessingError("Invalid event payload") from None

    if not isinstance(payload, dict):
        raise PermanentProcessingError("Invalid payload")

    amount = payload.get("amount")
    currency = payload.get("currency")

    if type(amount) is not int or not 0 < amount <= MAX_AMOUNT:
        raise PermanentProcessingError("Invalid amount")

    if currency != "INR":
        raise PermanentProcessingError("Unsupported currency")

    if event.event_type == "payment.captured":
        debit_account = "cash"
        credit_account = "merchant_payable"

    elif event.event_type == "refund.processed":
        debit_account = "merchant_payable"
        credit_account = "cash"

    else:
        raise PermanentProcessingError("Unsupported event type")

    transaction = LedgerTransaction(
        event_id=event.id,
    )

    session.add(transaction)
    session.flush()

    debit_entry = LedgerEntry(
        transaction_id=transaction.id,
        account=debit_account,
        direction=Direction.DEBIT,
        amount=amount,
    )

    credit_entry = LedgerEntry(
        transaction_id=transaction.id,
        account=credit_account,
        direction=Direction.CREDIT,
        amount=amount,
    )

    session.add_all([debit_entry, credit_entry])
