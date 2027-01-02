"""End-to-end external API calls with real bhq_ keys on in-memory MoneyDb."""
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app import auth, database
from app.budget_figures import period_figures
from app.routers import external_budget

from .money_db import MoneyDb


def _external_client(money: MoneyDb) -> TestClient:
    app = FastAPI()
    app.include_router(external_budget.router, prefix="/api")

    def override_get_db():
        yield money.db

    app.dependency_overrides[database.get_db] = override_get_db
    return TestClient(app)


def _keys(money: MoneyDb) -> tuple[str, str]:
    write_key, write_prefix, write_hash = auth.create_external_api_key_material()
    ro_key, ro_prefix, ro_hash = auth.create_external_api_key_material()
    money.user.external_api_key_prefix = write_prefix
    money.user.external_api_key_hash = write_hash
    money.user.external_api_key_ro_prefix = ro_prefix
    money.user.external_api_key_ro_hash = ro_hash
    money.db.commit()
    return write_key, ro_key


def test_external_note_hidden_duplicate_with_real_keys():
    money = MoneyDb()
    money.plan(2027, 1, ("groceries", 1000.0))
    write_key, ro_key = _keys(money)
    txn = money.debit(40, "groceries")
    hidden = money.debit(15, "groceries", hidden=True)
    before = period_figures(money.db, money.user, 2027, 1)
    client = _external_client(money)

    noted = client.patch(
        f"/api/external/transactions/{txn.id}/note",
        json={"note": "Local test"},
        headers={"Authorization": f"Bearer {write_key}"},
    )
    assert noted.status_code == 200
    assert noted.json()["note"] == "Local test"

    assert client.patch(
        f"/api/external/transactions/{txn.id}/note",
        json={"note": "nope"},
        headers={"Authorization": f"Bearer {ro_key}"},
    ).status_code == 403

    review = client.post(
        "/api/external/transactions/hidden/review",
        json={"action": "keep_hidden", "transaction_ids": [hidden.id]},
        headers={"Authorization": f"Bearer {write_key}"},
    )
    assert review.status_code == 200 and review.json()["count"] == 1
    after_keep = period_figures(money.db, money.user, 2027, 1)
    assert before == after_keep

    original = money.debit(30, "dining_takeaways", day="2027-01-09")
    flagged = money.debit(30, "dining_takeaways", day="2027-01-09")
    flagged.possible_duplicate_of_id = original.id
    money.db.commit()

    cleared = client.delete(
        f"/api/external/transactions/{flagged.id}/duplicate-warning",
        headers={"Authorization": f"Bearer {write_key}"},
    )
    assert cleared.status_code == 200
    assert cleared.json()["possible_duplicate_of_id"] is None

    restore = client.post(
        "/api/external/transactions/hidden/review",
        json={"action": "restore", "transaction_ids": [hidden.id]},
        headers={"Authorization": f"Bearer {write_key}"},
    )
    assert restore.status_code == 200 and restore.json()["count"] == 1
    after_restore = period_figures(money.db, money.user, 2027, 1)
    assert after_restore["totals"]["spent"] == pytest.approx(before["totals"]["spent"] + 15 + 60)


def test_external_note_missing_transaction_returns_404():
    money = MoneyDb()
    write_key, _ = _keys(money)
    client = _external_client(money)
    response = client.patch(
        "/api/external/transactions/999999/note",
        json={"note": "x"},
        headers={"Authorization": f"Bearer {write_key}"},
    )
    assert response.status_code == 404