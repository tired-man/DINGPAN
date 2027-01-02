"""Dialect-aware idempotent UPSERT helpers for SQLite and PostgreSQL."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session


def upsert_rows(
    session: Session,
    model: type,
    rows: list[dict[str, Any]],
    index_elements: Sequence[str],
    update_columns: Sequence[str] | None = None,
    do_nothing: bool = False,
) -> int:
    """Perform dialect-aware batch UPSERT (SQLite & PostgreSQL).

    Args:
        session: Active SQLAlchemy Session.
        model: ORM model class.
        rows: List of column-value dicts.
        index_elements: Conflict unique key column names.
        update_columns: Columns to overwrite on conflict. If None, updates all
            present columns except `index_elements`, `id`, and `created_at`.
        do_nothing: If True, ignores conflicts instead of updating.

    Returns:
        Number of input rows submitted.
    """
    if not rows:
        return 0

    dialect_name = session.bind.dialect.name if session.bind is not None else "sqlite"
    insert_fn = pg_insert if dialect_name == "postgresql" else sqlite_insert

    # Process in chunks to stay comfortably below SQLite parameter limits (999/32766)
    chunk_size = 100
    index_set = set(index_elements)
    skip_on_update = index_set | {"id", "created_at"}

    for start in range(0, len(rows), chunk_size):
        chunk = rows[start : start + chunk_size]
        stmt = insert_fn(model.__table__).values(chunk)
        if do_nothing:
            stmt = stmt.on_conflict_do_nothing(index_elements=list(index_elements))
        else:
            if update_columns is None:
                all_keys: set[str] = set()
                for row in chunk:
                    all_keys.update(row.keys())
                cols = [c for c in all_keys if c not in skip_on_update]
            else:
                cols = list(update_columns)

            if cols:
                update_map = {c: getattr(stmt.excluded, c) for c in cols}
                stmt = stmt.on_conflict_do_update(
                    index_elements=list(index_elements),
                    set_=update_map,
                )
            else:
                stmt = stmt.on_conflict_do_nothing(index_elements=list(index_elements))
        session.execute(stmt)

    return len(rows)
