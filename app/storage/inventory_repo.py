"""Read-only snapshot queries for streaming large order inventory exports."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from pathlib import Path

from app.inventory.models import INVENTORY_FIELDS

_ALLOWED_FIELDS = frozenset(INVENTORY_FIELDS)


def iter_order_inventory_batches(
    database_path: str | Path,
    order_id: int,
    fields: Sequence[str],
    batch_size: int,
) -> Iterator[list[sqlite3.Row]]:
    """Stream order inventory rows inside a single read-only SQLite snapshot."""
    if not fields or any(field not in _ALLOWED_FIELDS for field in fields):
        raise ValueError('Invalid inventory export field list')
    columns = ', '.join(fields)
    connection = sqlite3.connect(Path(database_path).resolve().as_uri() + '?mode=ro', uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute('BEGIN')
        cursor = connection.execute(
            f'SELECT {columns} FROM inventory WHERE order_id=? ORDER BY id',
            (order_id,),
        )
        while batch := cursor.fetchmany(batch_size):
            yield batch
    finally:
        connection.close()
