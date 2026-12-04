"""Transactional restock announcements and leased delivery of their recipient snapshots."""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

import aiosqlite

if TYPE_CHECKING:
    from app.storage.database import Database

RESTOCK_NOTIFICATION_THRESHOLD = 1000
DELIVERY_LEASE_SECONDS = 120

NOTIFICATIONS_SQL = """CREATE TABLE IF NOT EXISTS restock_notifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product_id INTEGER NOT NULL,
        product_name TEXT NOT NULL,
        added_quantity INTEGER NOT NULL CHECK(added_quantity > 0),
        stock_quantity INTEGER NOT NULL,
        unit_price INTEGER NOT NULL,
        created_at INTEGER NOT NULL
    )"""
DELIVERIES_SQL = """CREATE TABLE IF NOT EXISTS restock_deliveries (
        notification_id INTEGER NOT NULL REFERENCES restock_notifications(id),
        user_id INTEGER NOT NULL REFERENCES users(user_id),
        status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','sent','skipped')),
        attempts INTEGER NOT NULL DEFAULT 0,
        available_at REAL NOT NULL DEFAULT 0,
        claimed_until REAL NOT NULL DEFAULT 0,
        lease_token TEXT,
        PRIMARY KEY(notification_id, user_id)
    )"""


async def initialize_restock_schema(connection: aiosqlite.Connection) -> None:
    await connection.execute("""CREATE TABLE IF NOT EXISTS telegram_customers (
        user_id INTEGER PRIMARY KEY REFERENCES users(user_id),
        started_at INTEGER NOT NULL
    )""")
    # Anyone already in users has talked to the bot.
    await connection.execute("""INSERT OR IGNORE INTO telegram_customers(user_id, started_at)
        SELECT user_id, created_at FROM users WHERE user_id > 0""")
    schema = await (
        await connection.execute(
            "SELECT sql FROM sqlite_schema WHERE name='restock_notifications' AND type='table'"
        )
    ).fetchone()
    legacy = schema and 'added_quantity>1000' in ''.join(schema['sql'].lower().split())
    if legacy:
        await connection.execute(
            'ALTER TABLE restock_notifications RENAME TO restock_notifications_legacy'
        )
        await connection.execute(
            'ALTER TABLE restock_deliveries RENAME TO restock_deliveries_legacy'
        )
    await connection.execute(NOTIFICATIONS_SQL)
    await connection.execute(DELIVERIES_SQL)
    if legacy:
        await connection.execute(
            'INSERT INTO restock_notifications SELECT * FROM restock_notifications_legacy'
        )
        await connection.execute(
            'INSERT INTO restock_deliveries SELECT * FROM restock_deliveries_legacy'
        )
        await connection.execute('DROP TABLE restock_deliveries_legacy')
        await connection.execute('DROP TABLE restock_notifications_legacy')
    await connection.execute("""CREATE INDEX IF NOT EXISTS idx_restock_pending
        ON restock_deliveries(available_at, claimed_until) WHERE status='pending'""")


async def subscribe_customer(database: Database, user_id: int) -> None:
    async with database.connect() as connection:
        await connection.execute(
            'INSERT OR IGNORE INTO telegram_customers(user_id, started_at) VALUES(?,?)',
            (user_id, int(time.time())),
        )
        await connection.commit()


async def enqueue_restock(
    connection: aiosqlite.Connection, product: aiosqlite.Row, added_quantity: int
) -> None:
    stock = await (
        await connection.execute(
            'SELECT COUNT(*) FROM inventory WHERE product_id=? AND order_id IS NULL',
            (product['id'],),
        )
    ).fetchone()
    cursor = await connection.execute(
        """INSERT INTO restock_notifications(
            product_id, product_name, added_quantity, stock_quantity, unit_price, created_at
        ) VALUES(?,?,?,?,?,?)""",
        (
            product['id'],
            product['name'],
            added_quantity,
            stock[0],
            product['price'],
            int(time.time()),
        ),
    )
    await connection.execute(
        """INSERT INTO restock_deliveries(notification_id, user_id)
        SELECT ?, user_id FROM telegram_customers WHERE user_id > 0""",
        (cursor.lastrowid,),
    )


@dataclass(frozen=True)
class RestockDelivery:
    notification_id: int
    user_id: int
    product_id: int
    product_name: str
    added_quantity: int
    stock_quantity: int
    unit_price: int
    language: str
    attempts: int
    lease_token: str


async def claim_deliveries(
    database: Database, limit: int = 25, now: float | None = None
) -> list[RestockDelivery]:
    timestamp = time.time() if now is None else now
    async with database.connect() as connection:
        ready = await (
            await connection.execute(
                """SELECT 1 FROM restock_deliveries
                WHERE status='pending' AND available_at<=? AND claimed_until<=?
                LIMIT 1""",
                (timestamp, timestamp),
            )
        ).fetchone()
        if ready is None:
            return []
        await connection.execute('BEGIN IMMEDIATE')
        rows = await (
            await connection.execute(
                """SELECT notification.*, delivery.user_id, delivery.attempts, customer.language
                FROM restock_deliveries delivery
                JOIN restock_notifications notification ON notification.id=delivery.notification_id
                JOIN users customer ON customer.user_id=delivery.user_id
                WHERE delivery.status='pending' AND delivery.available_at<=?
                    AND delivery.claimed_until<=?
                ORDER BY delivery.notification_id, delivery.user_id LIMIT ?""",
                (timestamp, timestamp, limit),
            )
        ).fetchall()
        if not rows:
            await connection.rollback()
            return []
        claimed_until = timestamp + DELIVERY_LEASE_SECONDS
        claimed: list[RestockDelivery] = []
        updates: list[tuple[float, str, int, int]] = []
        for delivery in rows:
            lease_token = secrets.token_hex(16)
            updates.append((claimed_until, lease_token, delivery['id'], delivery['user_id']))
            claimed.append(
                RestockDelivery(
                    notification_id=delivery['id'],
                    user_id=delivery['user_id'],
                    product_id=delivery['product_id'],
                    product_name=delivery['product_name'],
                    added_quantity=delivery['added_quantity'],
                    stock_quantity=delivery['stock_quantity'],
                    unit_price=delivery['unit_price'],
                    language=delivery['language'],
                    attempts=delivery['attempts'] + 1,
                    lease_token=lease_token,
                )
            )
        await connection.executemany(
            """UPDATE restock_deliveries SET attempts=attempts+1, claimed_until=?, lease_token=?
            WHERE notification_id=? AND user_id=?""",
            updates,
        )
        await connection.commit()
        return claimed


async def claim_delivery(database: Database, now: float | None = None) -> RestockDelivery | None:
    claimed = await claim_deliveries(database, limit=1, now=now)
    return claimed[0] if claimed else None


async def finish_deliveries(
    database: Database, outcomes: list[tuple[RestockDelivery, bool, float | None]]
) -> None:
    if not outcomes:
        return
    rows = [
        (
            'pending' if retry_at is not None else ('skipped' if skipped else 'sent'),
            retry_at or 0,
            delivery.notification_id,
            delivery.user_id,
            delivery.lease_token,
        )
        for delivery, skipped, retry_at in outcomes
    ]
    async with database.connect() as connection:
        await connection.execute('BEGIN IMMEDIATE')
        await connection.executemany(
            """UPDATE restock_deliveries
            SET status=?, available_at=?, claimed_until=0, lease_token=NULL
            WHERE notification_id=? AND user_id=? AND lease_token=?""",
            rows,
        )
        await connection.commit()


async def finish_delivery(
    database: Database,
    delivery: RestockDelivery,
    *,
    skipped: bool = False,
    retry_at: float | None = None,
) -> None:
    await finish_deliveries(database, [(delivery, skipped, retry_at)])
