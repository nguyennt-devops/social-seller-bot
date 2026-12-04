"""Calendar-aligned revenue buckets in the shop's UTC+7 timezone."""

from datetime import datetime, timedelta
from typing import Literal

import aiosqlite

from app.core.constants import LOCAL_TZ

RevenuePeriod = Literal['12months', '7days', '24hours']


async def revenue_series(connection: aiosqlite.Connection, period: RevenuePeriod, now: int):
    local = datetime.fromtimestamp(now, LOCAL_TZ)
    if period == '12months':
        current = local.year * 12 + local.month - 1
        dates = [
            local.replace(
                year=month // 12,
                month=month % 12 + 1,
                day=1,
                hour=0,
                minute=0,
                second=0,
                microsecond=0,
            )
            for month in range(current - 11, current + 1)
        ]
        key_format, sql_format = '%Y-%m', '%Y-%m'
        labels = [date.strftime('%m/%y') for date in dates]
    elif period == '24hours':
        current = local.replace(minute=0, second=0, microsecond=0)
        dates = [current - timedelta(hours=23 - index) for index in range(24)]
        key_format, sql_format = '%Y-%m-%dT%H:00', '%Y-%m-%dT%H:00'
        labels = [date.strftime('%H:00') for date in dates]
    else:
        current = local.replace(hour=0, minute=0, second=0, microsecond=0)
        dates = [current - timedelta(days=6 - index) for index in range(7)]
        key_format, sql_format = '%Y-%m-%d', '%Y-%m-%d'
        labels = [f'{date.day}/{date.month}' for date in dates]
    rows = await (
        await connection.execute(
            f"""SELECT strftime('{sql_format}', created_at, 'unixepoch', '+7 hours') AS bucket,
                SUM(amount) AS revenue, COUNT(*) AS orders FROM orders
                WHERE amount>0 AND created_at >= ? AND created_at <= ? GROUP BY bucket""",
            (int(dates[0].timestamp()), now),
        )
    ).fetchall()
    values = {row['bucket']: row for row in rows}
    points = []
    for date, label in zip(dates, labels):
        key = date.strftime(key_format)
        row = values.get(key)
        points.append(
            {
                'key': key,
                'label': label,
                'revenue': row['revenue'] if row else 0,
                'orders': row['orders'] if row else 0,
            }
        )
    return {'period': period, 'points': points}
