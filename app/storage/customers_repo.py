"""Customer directory queries, detail views, and audited balance adjustments."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Literal

import aiosqlite

from app.core.errors import ShopError
from app.storage.transactions_repo import search_text

if TYPE_CHECKING:
    from app.storage.database import Database

CustomerSegment = Literal['all', 'has_balance', 'buyers']


async def initialize_customer_schema(connection: aiosqlite.Connection) -> None:
    await connection.execute("""CREATE TABLE IF NOT EXISTS customer_balance_adjustments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(user_id),
        admin_id INTEGER NOT NULL REFERENCES users(user_id),
        delta INTEGER NOT NULL CHECK(delta <> 0),
        balance_after INTEGER NOT NULL CHECK(balance_after >= 0),
        note TEXT NOT NULL,
        created_at INTEGER NOT NULL
    )""")
    await connection.execute("""CREATE INDEX IF NOT EXISTS idx_balance_adjustments_user
        ON customer_balance_adjustments(user_id, id DESC)""")


async def list_customers(
    database: Database,
    *,
    segment: CustomerSegment = 'all',
    query: str = '',
    offset: int = 0,
    limit: int = 20,
    admin_ids: frozenset[int] = frozenset(),
) -> dict:
    cleaned = search_text(query.strip().removeprefix('@'))
    async with database.connect() as connection:
        await connection.execute('BEGIN')
        if cleaned:
            await connection.create_function('SEARCH_TEXT', 1, search_text, deterministic=True)
        summary = dict(
            await (
                await connection.execute("""SELECT
                    COUNT(*) AS total,
                    COALESCE(SUM(u.balance > 0), 0) AS has_balance,
                    COALESCE(SUM(EXISTS (
                        SELECT 1 FROM orders o WHERE o.user_id=u.user_id AND o.amount>0
                    )), 0) AS buyers,
                    COALESCE(SUM(u.balance), 0) AS total_balance,
                    COALESCE(SUM(u.total_topup), 0) AS total_topup,
                    COALESCE(SUM(u.total_spent), 0) AS total_spent
                FROM users u""")
            ).fetchone()
        )
        filters: list[str] = []
        parameters: list[str | int] = []
        if segment == 'has_balance':
            filters.append('u.balance > 0')
        elif segment == 'buyers':
            filters.append(
                'EXISTS (SELECT 1 FROM orders o WHERE o.user_id=u.user_id AND o.amount>0)'
            )
        if cleaned:
            filters.append(
                """instr(SEARCH_TEXT(COALESCE(u.full_name,'') || ' ' || COALESCE(u.username,'')
                || ' ' || CAST(u.user_id AS TEXT)), ?) > 0"""
            )
            parameters.append(cleaned)
        where = f' WHERE {" AND ".join(filters)}' if filters else ''
        total = (
            await (
                await connection.execute('SELECT COUNT(*) FROM users u' + where, parameters)
            ).fetchone()
        )[0]
        rows = await (
            await connection.execute(
                """SELECT u.user_id, u.username, u.full_name, u.language,
                    u.balance, u.total_topup, u.total_spent, u.created_at,
                    (SELECT COUNT(*) FROM orders o WHERE o.user_id=u.user_id AND o.amount>0) AS orders_count
                FROM users u"""
                + where
                + ' ORDER BY u.balance DESC, u.total_spent DESC, u.created_at DESC LIMIT ? OFFSET ?',
                (*parameters, limit, offset),
            )
        ).fetchall()
    return {
        'items': [{**dict(row), 'is_admin': row['user_id'] in admin_ids} for row in rows],
        'total': total,
        'has_more': offset + len(rows) < total,
        'summary': summary,
    }


async def customer_detail(
    database: Database, user_id: int, *, admin_ids: frozenset[int] = frozenset()
) -> dict:
    async with database.connect() as connection:
        await connection.execute('BEGIN')
        row = await (
            await connection.execute(
                """SELECT u.user_id, u.username, u.full_name, u.language,
                    u.balance, u.total_topup, u.total_spent, u.created_at,
                    (SELECT COUNT(*) FROM orders o WHERE o.user_id=u.user_id AND o.amount>0) AS orders_count
                FROM users u WHERE u.user_id=?""",
                (user_id,),
            )
        ).fetchone()
        if row is None:
            raise ShopError('Không tìm thấy khách hàng.', 'customer_not_found', 404)
        orders = await (
            await connection.execute(
                """SELECT order_id, product_name, quantity, amount, created_at, delivered_at
                FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 10""",
                (user_id,),
            )
        ).fetchall()
        topups = await (
            await connection.execute(
                """SELECT id, reference, amount, method, status, created_at, processed_at
                FROM topups WHERE user_id=? ORDER BY id DESC LIMIT 10""",
                (user_id,),
            )
        ).fetchall()
        adjustments = await (
            await connection.execute(
                """SELECT id, admin_id, delta, balance_after, note, created_at
                FROM customer_balance_adjustments WHERE user_id=? ORDER BY id DESC LIMIT 10""",
                (user_id,),
            )
        ).fetchall()
    return {
        **dict(row),
        'is_admin': row['user_id'] in admin_ids,
        'orders': [dict(item) for item in orders],
        'topups': [dict(item) for item in topups],
        'adjustments': [dict(item) for item in adjustments],
    }


async def adjust_customer_balance(
    database: Database,
    *,
    user_id: int,
    admin_id: int,
    action: Literal['credit', 'debit'],
    amount: int,
    note: str,
) -> dict:
    delta = amount if action == 'credit' else -amount
    stamp = int(time.time())
    async with database.connect() as connection:
        await connection.execute('BEGIN IMMEDIATE')
        row = await (
            await connection.execute('SELECT balance FROM users WHERE user_id=?', (user_id,))
        ).fetchone()
        if row is None:
            raise ShopError('Không tìm thấy khách hàng.', 'customer_not_found', 404)
        balance_after = row['balance'] + delta
        if balance_after < 0:
            raise ShopError(
                'Số dư hiện tại của khách không đủ để trừ số tiền này.',
                'insufficient_balance',
                409,
            )
        await connection.execute(
            'UPDATE users SET balance=? WHERE user_id=?', (balance_after, user_id)
        )
        await connection.execute(
            """INSERT INTO customer_balance_adjustments(user_id, admin_id, delta, balance_after, note, created_at)
            VALUES(?,?,?,?,?,?)""",
            (user_id, admin_id, delta, balance_after, note, stamp),
        )
        await connection.commit()
    return {
        'user_id': user_id,
        'delta': delta,
        'balance': balance_after,
        'note': note,
        'created_at': stamp,
    }
