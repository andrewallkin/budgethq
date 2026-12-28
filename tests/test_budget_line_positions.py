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
        db = _fake_db(existing)
        data = _data(
            needs=[
                CategoryBase(id=2, name="Food", amount=100.0),
                CategoryBase(id=1, name="Rent", amount=100.0),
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
