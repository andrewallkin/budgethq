"""Shared transaction note updates for the website and external API."""

from fastapi import HTTPException

from .transaction_mutations import _get_owned_transaction


def clean_transaction_note(note) -> str | None:
    if note is None:
        return None
    text = str(note).strip()
    if len(text) > 255:
        raise HTTPException(status_code=422, detail="Note can't be longer than 255 characters")
    return text or None


def set_transaction_note(db, user_id: int, transaction_id: int, note):
    """Set or clear the general transaction note. Does not touch budget period or covers."""
    txn = _get_owned_transaction(db, user_id, transaction_id)
    txn.note = clean_transaction_note(note)
    db.commit()
    db.refresh(txn)
    return txn