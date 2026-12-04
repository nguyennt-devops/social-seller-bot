import unittest
from datetime import datetime

import aiosqlite

from app.storage.revenue_repo import revenue_series


class RevenueTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.connection = await aiosqlite.connect(':memory:')
        self.connection.row_factory = aiosqlite.Row
        await self.connection.execute('CREATE TABLE orders(created_at INTEGER, amount INTEGER)')
        self.now = int(datetime.fromisoformat('2026-01-01T00:30:00+07:00').timestamp())
        rows = [
            ('2025-01-31T23:59:59+07:00', 999),
            ('2025-02-01T00:00:00+07:00', 100),
            ('2025-12-25T23:59:59+07:00', 200),
            ('2025-12-26T00:00:00+07:00', 300),
            ('2025-12-31T00:59:59+07:00', 400),
            ('2025-12-31T01:00:00+07:00', 500),
            ('2025-12-31T23:59:59+07:00', 600),
            ('2026-01-01T00:30:00+07:00', 700),
            ('2026-01-01T00:30:01+07:00', 999),
        ]
        await self.connection.executemany(
            'INSERT INTO orders VALUES(?,?)',
            [(int(datetime.fromisoformat(date).timestamp()), amount) for date, amount in rows],
        )

    async def asyncTearDown(self):
        await self.connection.close()

    async def test_twelve_months_cross_year_and_exclude_outside_window(self):
        chart = await revenue_series(self.connection, '12months', self.now)
        self.assertEqual(len(chart['points']), 12)
        self.assertEqual(chart['points'][0]['key'], '2025-02')
        self.assertEqual(chart['points'][-1]['key'], '2026-01')
        self.assertEqual(sum(point['revenue'] for point in chart['points']), 2800)
        self.assertEqual(chart['points'][-2]['revenue'], 2000)
        self.assertEqual(chart['points'][1]['orders'], 0)

    async def test_seven_calendar_days_use_vietnam_midnight(self):
        chart = await revenue_series(self.connection, '7days', self.now)
        self.assertEqual(len(chart['points']), 7)
        self.assertEqual(chart['points'][0]['key'], '2025-12-26')
        self.assertEqual(chart['points'][-1]['key'], '2026-01-01')
        self.assertEqual(chart['points'][-1]['revenue'], 700)
        self.assertEqual(chart['points'][-2]['revenue'], 1500)
        self.assertEqual(sum(point['revenue'] for point in chart['points']), 2500)

    async def test_twenty_four_hour_buckets_cross_midnight_without_duplicates(self):
        chart = await revenue_series(self.connection, '24hours', self.now)
        self.assertEqual(len(chart['points']), 24)
        self.assertEqual(chart['points'][0]['key'], '2025-12-31T01:00')
        self.assertEqual(chart['points'][-1]['key'], '2026-01-01T00:00')
        self.assertEqual(sum(point['revenue'] for point in chart['points']), 1800)
        self.assertEqual(len({point['key'] for point in chart['points']}), 24)

    async def test_empty_periods_and_leap_day_keep_all_buckets(self):
        await self.connection.execute('DELETE FROM orders')
        now = int(datetime.fromisoformat('2024-03-01T01:00:00+07:00').timestamp())
        for period, count in [('12months', 12), ('7days', 7), ('24hours', 24)]:
            chart = await revenue_series(self.connection, period, now)
            self.assertEqual(len(chart['points']), count)
            self.assertTrue(
                all(point['revenue'] == 0 and point['orders'] == 0 for point in chart['points'])
            )
        daily = await revenue_series(self.connection, '7days', now)
        self.assertIn('2024-02-29', [point['key'] for point in daily['points']])
