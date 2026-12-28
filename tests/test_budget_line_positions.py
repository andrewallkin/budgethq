"""Issue #119: budget line positions and stable line ids.

Covers the position column, the migration backfill, ordered plan reads,
in-place saves that keep ids stable, and foreign-id rejection.
"""
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import sqlalchemy as sa
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app import models
from app.routers.budget import (
    BudgetData,
    CategoryBase,
    _ensure_saved_plan,
    _line_payload,
    _replace_lines,
)


def _data(needs=None, wants=None, savings=None, **kwargs) -> BudgetData:
    return BudgetData(
        salary=30000,
        needs=needs or [],
        wants=wants or [],
        savings=savings or [],
        **kwargs,
    )


def _line(line_id, type_="needs", name="Rent", position=0) -> models.BudgetCategory:
    return models.BudgetCategory(
        id=line_id,
        budget_id=7,
        type=type_,
        name=name,
        amount=100.0,
        transaction_category="bills",
        excluded=False,
        allocation_tier="fixed",
        position=position,
    )


def _fake_db(existing):
    db = MagicMock()
    db.query.return_value.filter.return_value.all.return_value = list(existing)
    db.query.return_value.filter.return_value.first.return_value = None
    return db


class TestModelPosition:
    def test_budget_category_has_position_column(self):
        col = models.BudgetCategory.__table__.columns["position"]
        assert col.nullable is True

    def test_budget_relationship_model_is_unchanged(self):
        cols = {c.name for c in models.BudgetCategory.__table__.columns}
        assert {"budget_id", "type", "name", "amount", "position"} <= cols


class TestLinePayload:
    def test_payload_includes_id_and_position(self):
        plan = SimpleNamespace(
            lines=[
                _line(11, "needs", "Rent", position=0),
                _line(12, "needs", "Food", position=1),
            ]
        )
        payload = _line_payload(plan.lines, "needs")
        assert payload == [
            {
                "id": 11,
                "position": 0,
                "name": "Rent",
                "amount": 100.0,
                "transaction_category": "bills",
                "excluded": False,
                "allocation_tier": "fixed",
            },
            {
                "id": 12,
                "position": 1,
                "name": "Food",
                "amount": 100.0,
                "transaction_category": "bills",
                "excluded": False,
                "allocation_tier": "fixed",
            },
        ]


class TestReplaceLines:
    def test_reorder_only_save_keeps_every_line_id(self):
        existing = [
            _line(1, "needs", "Rent", position=0),
            _line(2, "needs", "Food", position=1),
        ]
        for line in existing:
            line.due_day = 5
        db = _fake_db(existing)
        data = _data(
            needs=[
                CategoryBase(id=2, name="Food", amount=100.0, transaction_category="bills", allocation_tier="fixed"),
                CategoryBase(id=1, name="Rent", amount=100.0, transaction_category="bills", allocation_tier="fixed"),
            ]
        )
        _replace_lines(db, 7, data)
        db.delete.assert_not_called()
        db.add.assert_not_called()
        # Every stored line keeps its id, name and amount; only position moves.
        assert [(line.id, line.name, line.amount, line.position) for line in existing] == [
            (1, "Rent", 100.0, 1),
            (2, "Food", 100.0, 0),
        ]
        # A reorder-only save round-trips every field unchanged: category,
        # excluded flag, allocation tier and due_day are preserved as stored.
        assert [(line.transaction_category, line.excluded, line.allocation_tier, line.due_day) for line in existing] == [
            ("bills", False, "fixed", 5),
            ("bills", False, "fixed", 5),
        ]

    def test_save_updates_other_fields_in_place(self):
        existing = [_line(1, "needs", "Rent", position=0)]
        db = _fake_db(existing)
        data = _data(
            needs=[
                CategoryBase(
                    id=1,
                    name="Rent",
                    amount=120.0,
                    transaction_category="groceries",
                    excluded=True,
                    allocation_tier="disposable",
                )
            ]
        )
        _replace_lines(db, 7, data)
        db.add.assert_not_called()
        db.delete.assert_not_called()
        line = existing[0]
        assert (line.id, line.name, line.amount) == (1, "Rent", 120.0)
        assert (line.transaction_category, line.excluded, line.allocation_tier) == ("groceries", True, "disposable")

    def test_new_lines_go_at_the_end_of_their_section(self):
        existing = [_line(1, "needs", "Rent", position=0)]
        db = _fake_db(existing)
        data = _data(
            needs=[
                CategoryBase(id=1, name="Rent", amount=100.0),
                CategoryBase(name="Food", amount=50.0),
            ]
        )
        _replace_lines(db, 7, data)
        db.add.assert_called_once()
        added = db.add.call_args[0][0]
        assert added.position == 1
        assert added.name == "Food"
        assert added.id is None

    def test_missing_line_is_deleted(self):
        existing = [_line(1), _line(2, name="Food", position=1)]
        db = _fake_db(existing)
        data = _data(needs=[CategoryBase(id=1, name="Rent", amount=100.0)])
        _replace_lines(db, 7, data)
        db.delete.assert_called_once()
        assert db.delete.call_args[0][0] is existing[1]

    def test_foreign_line_id_is_rejected_with_400(self):
        db = _fake_db([])
        data = _data(needs=[CategoryBase(id=99, name="Rent", amount=100.0)])
        with pytest.raises(HTTPException) as exc_info:
            _replace_lines(db, 7, data)
        assert exc_info.value.status_code == 400
        db.add.assert_not_called()

    def test_id_refiled_under_another_section_is_rejected_with_400(self):
        existing = [_line(1, "needs", "Rent", position=0)]
        db = _fake_db(existing)
        data = _data(wants=[CategoryBase(id=1, name="Rent", amount=100.0)])
        with pytest.raises(HTTPException) as exc_info:
            _replace_lines(db, 7, data)
        assert exc_info.value.status_code == 400
        assert "section" in exc_info.value.detail

    def test_positions_are_numbered_per_section(self):
        db = _fake_db([])
        data = _data(
            needs=[CategoryBase(name="Rent", amount=100.0)],
            wants=[CategoryBase(name="Coffee", amount=20.0), CategoryBase(name="Gym", amount=30.0)],
            savings=[CategoryBase(name="TFSA", amount=500.0)],
        )
        _replace_lines(db, 7, data)
        added = [call[0][0] for call in db.add.call_args_list]
        assert [(line.type, line.position) for line in added] == [
            ("needs", 0),
            ("wants", 0),
            ("wants", 1),
            ("savings", 0),
        ]


class TestEnsureSavedPlan:
    def test_copies_position_to_the_new_period_lines(self):
        source_lines = [
            _line(1, "needs", "Rent", position=0),
            _line(2, "needs", "Food", position=1),
        ]
        db = _fake_db([])
        plan = SimpleNamespace(
            legacy_salary=0,
            start_day=1,
            lines=source_lines,
        )
        user = SimpleNamespace(id=1)
        with patch("app.routers.budget.load_resolved_plan", return_value=plan):
            budget = _ensure_saved_plan(db, user, 2026, 2)
        assert budget.period_end_year == 2026
        added = [call[0][0] for call in db.add.call_args_list if isinstance(call[0][0], models.BudgetCategory)]
        assert [line.position for line in added] == [0, 1]
        assert [line.name for line in added] == ["Rent", "Food"]


def _load_migration():
    path = (
        Path(__file__).resolve().parent.parent
        / "backend" / "alembic" / "versions" / "057_budget_line_positions.py"
    )
    spec = importlib.util.spec_from_file_location("migration_057", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _FakeOp:
    """Stands in for alembic.op so the migration runs against a plain connection."""

    def __init__(self, conn):
        self._conn = conn

    def get_bind(self):
        return self._conn

    def add_column(self, table, column):
        self._conn.execute(sa.text(f"ALTER TABLE {table} ADD COLUMN {column.name} {column.type}"))

    def drop_column(self, table, name):
        self._conn.execute(sa.text(f"ALTER TABLE {table} DROP COLUMN {name}"))


class TestMigration:
    def test_backfill_numbers_rows_by_id_within_budget_and_type(self, monkeypatch):
        module = _load_migration()
        engine = sa.create_engine("sqlite:///:memory:")
        conn = engine.connect()
        conn.execute(
            sa.text(
                "CREATE TABLE budget_categories ("
                "id INTEGER PRIMARY KEY, budget_id INTEGER, type VARCHAR)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO budget_categories (id, budget_id, type) VALUES "
                "(1, 10, 'needs'), (2, 10, 'savings'), (3, 10, 'needs'), "
                "(4, 11, 'needs'), (5, 10, 'needs')"
            )
        )
        monkeypatch.setattr(module, "op", _FakeOp(conn))
        module.upgrade()
        rows = conn.execute(
            sa.text("SELECT id, position FROM budget_categories ORDER BY id")
        ).fetchall()
        # Numbered by id within each (budget_id, type): 1, 3, 5 are the
        # budget-10 needs lines; 2 is budget-10 savings; 4 is budget-11 needs.
        assert dict(rows) == {1: 0, 2: 0, 3: 1, 4: 0, 5: 2}

    def test_downgrade_removes_the_position_column(self, monkeypatch):
        module = _load_migration()
        engine = sa.create_engine("sqlite:///:memory:")
        conn = engine.connect()
        conn.execute(
            sa.text(
                "CREATE TABLE budget_categories ("
                "id INTEGER PRIMARY KEY, budget_id INTEGER, type VARCHAR)"
            )
        )
        monkeypatch.setattr(module, "op", _FakeOp(conn))
        module.upgrade()
        module.downgrade()
        columns = {
            row[1]
            for row in conn.execute(sa.text("PRAGMA table_info(budget_categories)")).fetchall()
        }
        assert "position" not in columns


# --- API-level tests against a real (in-memory sqlite) session ---
#
# The unit tests above run against MagicMock sessions; these cover the full
# request path so the order round-trip and the id-stability contract are
# checked against real queries.

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app import auth, database  # noqa: E402
from app.budget_plans import load_resolved_plan  # noqa: E402
from app.routers.budget import router as budget_router, update_budget_line  # noqa: E402

# Far-future periods so `period_is_past` keeps them editable whenever the
# suite runs.
SOURCE_YEAR, SOURCE_MONTH = 2098, 12
TARGET_YEAR, TARGET_MONTH = 2099, 1


@pytest.fixture()
def api():
    engine = sa.create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    models.Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    db = session_factory()
    user = models.User(username="tester")
    db.add(user)
    db.commit()

    app = FastAPI()
    app.include_router(budget_router, prefix="/api")

    def _override_db():
        yield db

    async def _override_user():
        return user

    app.dependency_overrides[database.get_db] = _override_db
    app.dependency_overrides[auth.get_current_user] = _override_user
    client = TestClient(app)
    return SimpleNamespace(client=client, db=db, user=user)


def _seed_source_plan(db, user_id=1, positions=(0, 1), names=("Rent", "Food")):
    budget = models.Budget(
        user_id=user_id,
        salary=30000,
        period_end_year=SOURCE_YEAR,
        period_end_month=SOURCE_MONTH,
    )
    db.add(budget)
    db.flush()
    lines = [
        models.BudgetCategory(
            budget_id=budget.id,
            type="needs",
            name=name,
            amount=100.0,
            transaction_category="bills",
            allocation_tier="fixed",
            position=position,
        )
        for name, position in zip(names, positions)
    ]
    db.add_all(lines)
    db.commit()
    return budget, lines


class TestBudgetApiOrderRoundTrip:
    def test_save_then_get_returns_position_order_with_ids(self, api):
        api.client.post(
            "/api/budget/default_user",
            json={
                "salary": 30000,
                "needs": [
                    {"name": "Rent", "amount": 100.0},
                    {"name": "Food", "amount": 50.0},
                ],
                "wants": [{"name": "Coffee", "amount": 20.0}],
                "savings": [{"name": "TFSA", "amount": 500.0}],
                "period_end_year": TARGET_YEAR,
                "period_end_month": TARGET_MONTH,
            },
        )
        res = api.client.get(
            "/api/budget/default_user",
            params={"year": TARGET_YEAR, "month": TARGET_MONTH},
        )
        assert res.status_code == 200
        body = res.json()
        assert [line["name"] for line in body["needs"]] == ["Rent", "Food"]
        assert [line["position"] for line in body["needs"]] == [0, 1]
        assert all(line["id"] is not None for line in body["needs"] + body["wants"] + body["savings"])

    def test_reorder_save_keeps_ids_and_changes_order(self, api):
        api.client.post(
            "/api/budget/default_user",
            json={
                "salary": 30000,
                "needs": [{"name": "Rent", "amount": 100.0}, {"name": "Food", "amount": 50.0}],
                "wants": [],
                "savings": [],
                "period_end_year": TARGET_YEAR,
                "period_end_month": TARGET_MONTH,
            },
        )
        first = api.client.get(
            "/api/budget/default_user", params={"year": TARGET_YEAR, "month": TARGET_MONTH}
        ).json()
        ids = [line["id"] for line in first["needs"]]

        res = api.client.post(
            "/api/budget/default_user",
            json={
                "salary": 30000,
                "needs": [
                    {"id": ids[1], "name": "Food", "amount": 50.0},
                    {"id": ids[0], "name": "Rent", "amount": 100.0},
                ],
                "wants": [],
                "savings": [],
                "period_end_year": TARGET_YEAR,
                "period_end_month": TARGET_MONTH,
            },
        )
        assert res.status_code == 200
        second = api.client.get(
            "/api/budget/default_user", params={"year": TARGET_YEAR, "month": TARGET_MONTH}
        ).json()
        # The same two ids, now listed in the new order (Food first).
        assert [line["id"] for line in second["needs"]] == [ids[1], ids[0]]
        assert [line["name"] for line in second["needs"]] == ["Food", "Rent"]
        assert [line["position"] for line in second["needs"]] == [0, 1]

    def test_post_returns_saved_lines_with_ids(self, api):
        res = api.client.post(
            "/api/budget/default_user",
            json={
                "salary": 30000,
                "needs": [{"name": "Rent", "amount": 100.0}],
                "wants": [],
                "savings": [],
                "period_end_year": TARGET_YEAR,
                "period_end_month": TARGET_MONTH,
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "success"
        assert [line["name"] for line in body["needs"]] == ["Rent"]
        assert body["needs"][0]["id"] is not None

    def test_foreign_line_id_gives_400(self, api):
        api.client.post(
            "/api/budget/default_user",
            json={
                "salary": 30000,
                "needs": [{"name": "Rent", "amount": 100.0}],
                "wants": [],
                "savings": [],
                "period_end_year": TARGET_YEAR,
                "period_end_month": TARGET_MONTH,
            },
        )
        other = models.Budget(
            user_id=api.user.id,
            salary=0,
            period_end_year=SOURCE_YEAR,
            period_end_month=SOURCE_MONTH,
        )
        api.db.add(other)
        api.db.flush()
        foreign = models.BudgetCategory(budget_id=other.id, type="needs", name="Ghost", amount=1.0, position=0)
        api.db.add(foreign)
        api.db.commit()

        res = api.client.post(
            "/api/budget/default_user",
            json={
                "salary": 30000,
                "needs": [{"id": foreign.id, "name": "Ghost", "amount": 1.0}],
                "wants": [],
                "savings": [],
                "period_end_year": TARGET_YEAR,
                "period_end_month": TARGET_MONTH,
            },
        )
        assert res.status_code == 400
        assert res.json()["detail"] == "Budget line id does not belong to this period's plan"


class TestInheritedPeriodStability:
    def test_second_save_with_first_save_ids_succeeds(self, api):
        """Regression test for the stale-inherited-ids save failure.

        The page loads an inherited plan, saves (which creates this period's
        plan with new ids), then saves again with the ids the first save
        returned. That second save must succeed — not be rejected with 400.
        """
        _seed_source_plan(api.db, user_id=api.user.id)

        # The page reads the inherited plan and sends its line ids back.
        inherited = api.client.get(
            "/api/budget/default_user", params={"year": TARGET_YEAR, "month": TARGET_MONTH}
        ).json()
        assert inherited["plan_source"] == "inherited"
        payload = {
            "salary": 30000,
            "needs": [
                {"id": line["id"], "name": line["name"], "amount": line["amount"]}
                for line in inherited["needs"]
            ],
            "wants": [],
            "savings": [],
            "period_end_year": TARGET_YEAR,
            "period_end_month": TARGET_MONTH,
        }
        first_save = api.client.post("/api/budget/default_user", json=payload)
        assert first_save.status_code == 200

        # The response carries the plan's real ids; a second save using them
        # must not be rejected as foreign.
        saved_ids = [line["id"] for line in first_save.json()["needs"]]
        source_ids = [line["id"] for line in inherited["needs"]]
        assert saved_ids != source_ids
        second_payload = dict(payload)
        second_payload["needs"] = [
            {"id": line_id, "name": name, "amount": 100.0}
            for line_id, name in zip(saved_ids, ["Rent", "Food"])
        ]
        second_save = api.client.post("/api/budget/default_user", json=second_payload)
        assert second_save.status_code == 200
        assert [line["id"] for line in second_save.json()["needs"]] == saved_ids

    def test_inherited_period_shows_source_order_and_copies_positions(self, api):
        _seed_source_plan(api.db, user_id=api.user.id, positions=(1, 0))
        plan = load_resolved_plan(api.db, api.user, TARGET_YEAR, TARGET_MONTH)
        assert plan.plan_source == "inherited"
        assert [line.name for line in plan.lines] == ["Food", "Rent"]

        budget = _ensure_saved_plan(api.db, api.user, TARGET_YEAR, TARGET_MONTH)
        copied = (
            api.db.query(models.BudgetCategory)
            .filter(models.BudgetCategory.budget_id == budget.id)
            .order_by(models.BudgetCategory.position)
            .all()
        )
        assert [line.name for line in copied] == ["Food", "Rent"]
        assert [line.position for line in copied] == [0, 1]

    def test_lines_read_in_position_order_not_insert_order(self, api):
        budget = models.Budget(
            user_id=api.user.id,
            salary=30000,
            period_end_year=TARGET_YEAR,
            period_end_month=TARGET_MONTH,
        )
        api.db.add(budget)
        api.db.flush()
        rows = [
            models.BudgetCategory(budget_id=budget.id, type="needs", name="First", amount=1.0, position=2),
            models.BudgetCategory(budget_id=budget.id, type="needs", name="Second", amount=1.0, position=0),
            models.BudgetCategory(budget_id=budget.id, type="needs", name="Third", amount=1.0, position=1),
            models.BudgetCategory(budget_id=budget.id, type="needs", name="Legacy", amount=1.0, position=None),
        ]
        api.db.add_all(rows)
        api.db.commit()

        plan = load_resolved_plan(api.db, api.user, TARGET_YEAR, TARGET_MONTH)
        names = [line.name for line in plan.lines]
        assert names == ["Second", "Third", "First", "Legacy"]


class TestUpdateBudgetLine404:
    def test_stale_line_id_gives_404(self, api):
        _seed_source_plan(api.db, user_id=api.user.id)
        _ensure_saved_plan(api.db, api.user, TARGET_YEAR, TARGET_MONTH)
        missing_id = 99999
        with pytest.raises(HTTPException) as exc_info:
            update_budget_line(api.db, api.user, TARGET_YEAR, TARGET_MONTH, missing_id, {"amount": 5.0})
        assert exc_info.value.status_code == 404

    def test_foreign_period_line_id_gives_404(self, api):
        _seed_source_plan(api.db, user_id=api.user.id)
        source_lines = (
            api.db.query(models.BudgetCategory)
            .join(models.Budget, models.Budget.id == models.BudgetCategory.budget_id)
            .filter(models.Budget.period_end_year == SOURCE_YEAR, models.Budget.period_end_month == SOURCE_MONTH)
            .all()
        )
        foreign_id = source_lines[0].id
        # Give the target period its own saved plan; the source period's line
        # id is now stale for it and must not be updated through it.
        _ensure_saved_plan(api.db, api.user, TARGET_YEAR, TARGET_MONTH)
        with pytest.raises(HTTPException) as exc_info:
            update_budget_line(api.db, api.user, TARGET_YEAR, TARGET_MONTH, foreign_id, {"amount": 5.0})
        assert exc_info.value.status_code == 404

    def test_other_users_line_id_gives_404(self, api):
        other_user = models.User(username="other")
        api.db.add(other_user)
        api.db.commit()
        _, other_lines = _seed_source_plan(api.db, user_id=other_user.id)
        foreign_id = other_lines[0].id
        with pytest.raises(HTTPException) as exc_info:
            update_budget_line(api.db, api.user, TARGET_YEAR, TARGET_MONTH, foreign_id, {"amount": 5.0})
        assert exc_info.value.status_code == 404
