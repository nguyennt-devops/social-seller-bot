"""Read dashboard statistics and revenue without coupling SQL to HTTP routes."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.storage.reconciliation_repo import OPEN_ISSUE
from app.storage.revenue_repo import RevenuePeriod, revenue_series

if TYPE_CHECKING:
    from app.storage.database import Database


async def load_overview(database: Database, period: RevenuePeriod, timestamp: int) -> dict:
    async with database.connect() as connection:
        if await database.expire_topups(connection, timestamp):
            await connection.commit()
        stats = dict(
            await (
                await connection.execute(f"""SELECT
            (SELECT COUNT(*) FROM products WHERE deleted_at IS NULL) AS products,
            (SELECT COUNT(*) FROM products WHERE active=1 AND deleted_at IS NULL) AS active_products,
            (SELECT COUNT(*) FROM inventory i JOIN products p ON p.id=i.product_id
                WHERE i.order_id IS NULL AND p.deleted_at IS NULL) AS stock,
            (SELECT COUNT(*) FROM topups WHERE status='pending') AS pending_topups,
            (SELECT COUNT(*) FROM pay2s_transactions WHERE {OPEN_ISSUE}) AS payment_issues,
            (SELECT COUNT(*) FROM users) AS users,
            (SELECT COUNT(*) FROM orders WHERE amount>0) AS orders,
            (SELECT COALESCE(SUM(amount), 0) FROM orders) AS revenue
        """)
            ).fetchone()
        )
        chart = await revenue_series(connection, period, timestamp)
        daily_chart = (
            chart if period == '7days' else await revenue_series(connection, '7days', timestamp)
        )
    return {'stats': stats, 'chart': chart, 'daily_chart': daily_chart}
