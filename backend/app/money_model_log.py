"""A log of rows changed by the issue #126 data migrations, so a downgrade can restore them."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

CHANGES = sa.table(
    "money_model_changes",
    sa.column("id", sa.Integer),
    sa.column("revision", sa.String),
    sa.column("table_name", sa.String),
    sa.column("row_id", sa.Integer),
    sa.column("action", sa.String),
    sa.column("old_values", sa.JSON().with_variant(JSONB(), "postgresql")),
)


def insert_row(conn, revision: str, table: sa.TableClause, values: dict) -> int:
    row_id = conn.execute(sa.insert(table).values(**values).returning(table.c.id)).scalar_one()
    _log(conn, revision, table.name, row_id, "insert", None)
    return row_id


def update_row(conn, revision: str, table: sa.TableClause, row_id: int, values: dict) -> None:
    old = conn.execute(sa.select(*(table.c[key] for key in values)).where(table.c.id == row_id)).one()
    _log(conn, revision, table.name, row_id, "update", dict(old._mapping))
    conn.execute(sa.update(table).where(table.c.id == row_id).values(**values))


def delete_row(conn, revision: str, table: sa.TableClause, row_id: int) -> None:
    """Every column of the row must be listed on `table` and be a plain JSON value."""
    old = conn.execute(sa.select(table).where(table.c.id == row_id)).one()
    _log(conn, revision, table.name, row_id, "delete", dict(old._mapping))
    conn.execute(sa.delete(table).where(table.c.id == row_id))


def revert(conn, revision: str) -> int:
    """Undo a migration's changes, newest first. Rows deleted since then are skipped."""
    changes = conn.execute(sa.select(CHANGES).where(CHANGES.c.revision == revision).order_by(CHANGES.c.id.desc())).all()
    for change in changes:
        old = change.old_values or {}
        table = sa.table(change.table_name, sa.column("id", sa.Integer), *(sa.column(k) for k in old if k != "id"))
        if change.action == "insert":
            conn.execute(sa.delete(table).where(table.c.id == change.row_id))
        elif change.action == "update":
            conn.execute(sa.update(table).where(table.c.id == change.row_id).values(**old))
        else:
            conn.execute(sa.insert(table).values(**old))
    conn.execute(sa.delete(CHANGES).where(CHANGES.c.revision == revision))
    return len(changes)


def _log(conn, revision, table_name, row_id, action, old_values) -> None:
    conn.execute(
        sa.insert(CHANGES).values(
            revision=revision, table_name=table_name, row_id=row_id, action=action, old_values=old_values
        )
    )
