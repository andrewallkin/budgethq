"""External API tests for notes, hidden review, and duplicate warnings."""
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from tests.test_external_writes import _client, _readonly_auth_client


def test_patch_external_note():
    db = MagicMock()
    with patch("app.transaction_notes.set_transaction_note") as setter, \
         patch(
             "app.routers.external_budget._serialized_after_mutation",
             new=AsyncMock(return_value={"id": 5, "note": "hello"}),
         ):
        client = _client(db)
        response = client.patch("/api/external/transactions/5/note", json={"note": "hello"})
    assert response.status_code == 200
    setter.assert_called_once()
    assert response.json()["note"] == "hello"


def test_post_external_hidden_review_keep_hidden():
    db = MagicMock()
    with patch("app.transaction_mutations.mark_hidden_reviewed") as mark:
        client = _client(db)
        response = client.post(
            "/api/external/transactions/hidden/review",
            json={"action": "keep_hidden", "transaction_ids": [1, 2]},
        )
    assert response.status_code == 200
    mark.assert_called_once_with(db, 1, [1, 2])
    assert response.json()["count"] == 2


def test_delete_external_duplicate_warning():
    db = MagicMock()
    with patch("app.routers.external_budget.clear_duplicate_warning") as clear, \
         patch(
             "app.routers.external_budget._serialized_after_mutation",
             new=AsyncMock(return_value={"id": 9, "possible_duplicate_of_id": None}),
         ):
        client = _client(db)
        response = client.delete("/api/external/transactions/9/duplicate-warning")
    assert response.status_code == 200
    clear.assert_called_once_with(db, 1, 9)


def test_external_note_readonly_key_403():
    db = MagicMock()
    user = MagicMock(id=1)
    client = _readonly_auth_client(db)
    with patch("app.auth._resolve_external_key", return_value=(user, "read")):
        response = client.patch(
            "/api/external/transactions/5/note",
            json={"note": "nope"},
            headers={"Authorization": "Bearer bhq_read_only_key_123456789"},
        )
    assert response.status_code == 403


def test_external_hidden_review_readonly_key_403():
    db = MagicMock()
    user = MagicMock(id=1)
    client = _readonly_auth_client(db)
    with patch("app.auth._resolve_external_key", return_value=(user, "read")):
        response = client.post(
            "/api/external/transactions/hidden/review",
            json={"action": "keep_hidden", "transaction_ids": [1]},
            headers={"Authorization": "Bearer bhq_read_only_key_123456789"},
        )
    assert response.status_code == 403


def test_external_note_other_user_404():
    db = MagicMock()
    with patch(
        "app.transaction_notes.set_transaction_note",
        side_effect=HTTPException(status_code=404, detail="Transaction not found"),
    ):
        client = _client(db)
        response = client.patch("/api/external/transactions/999/note", json={"note": "x"})
    assert response.status_code == 404