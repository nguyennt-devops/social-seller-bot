import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from app.api_keys import hash_api_key
from app.storage.database import Database


class UserRoleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Database(
            str(Path(self.temp.name) / 'shop.db'),
            admin_ids={101},
            settings={'BOT_TOKEN': '123456:TEST', 'ADMIN_IDS': '101'},
        )
        await self.db.init()
        await self.db.ensure_user(202, 'second', 'Second User')

    async def asyncTearDown(self):
        self.temp.cleanup()

    async def test_database_bootstraps_one_admin_and_creates_api_key(self):
        admin = await self.db.user(101)
        self.assertEqual(admin['role'], 'admin')
        self.assertEqual((await self.db.user(202))['role'], 'user')
        key = await self.db.get_or_create_api_key(101)
        self.assertTrue(key.startswith('sk_'))
        self.assertEqual((await self.db.api_user(hash_api_key(key)))['user_id'], 101)
        async with self.db.connect() as conn:
            settings = await (
                await conn.execute('SELECT key FROM settings ORDER BY key')
            ).fetchall()
        self.assertEqual(
            [row['key'] for row in settings],
            ['ADMIN_IDS', 'API_KEY_ENCRYPTION_KEY', 'BOT_TOKEN'],
        )

        reopened = Database(self.db.path, admin_ids={101})
        await reopened.init()
        self.assertEqual((await reopened.user(101))['role'], 'admin')
        async with reopened.connect() as conn:
            admins = await (
                await conn.execute("SELECT user_id FROM users WHERE role='admin'")
            ).fetchall()
        self.assertEqual([row['user_id'] for row in admins], [101])

    async def test_existing_admin_roles_are_normalized_to_configured_admin(self):
        async with self.db.connect() as conn:
            await conn.execute("UPDATE users SET role='user' WHERE user_id=101")
            await conn.execute("UPDATE users SET role='admin' WHERE user_id=202")
            await conn.commit()
        await self.db.init()
        self.assertEqual((await self.db.user(101))['role'], 'admin')
        self.assertEqual((await self.db.user(202))['role'], 'user')

    async def test_database_rejects_multiple_admin_ids(self):
        path = str(Path(self.temp.name) / 'multiple.db')
        database = Database(path, admin_ids={101, 202})
        with self.assertRaises(ValueError):
            await database.init()

    async def test_legacy_username_column_is_removed_without_losing_users(self):
        path = str(Path(self.temp.name) / 'legacy.db')
        with closing(sqlite3.connect(path)) as legacy:
            legacy.execute('BEGIN')
            legacy.execute(
                """CREATE TABLE users (
                    user_id INTEGER PRIMARY KEY,
                    username TEXT NOT NULL,
                    full_name TEXT NOT NULL,
                    language TEXT NOT NULL DEFAULT 'vi',
                    balance INTEGER NOT NULL DEFAULT 0,
                    total_topup INTEGER NOT NULL DEFAULT 0,
                    total_spent INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL
                )"""
            )
            legacy.execute(
                'INSERT INTO users VALUES(?,?,?,?,?,?,?,?)',
                (202, 'old-name', 'Old User', 'vi', 50, 100, 25, 123),
            )
            legacy.commit()
        database = Database(path, admin_ids={101})
        await database.init()
        user = await database.user(202)
        self.assertEqual(
            (user['full_name'], user['balance'], user['role']), ('Old User', 50, 'user')
        )
        async with database.connect() as conn:
            columns = [
                row['name']
                for row in await (await conn.execute('PRAGMA table_info(users)')).fetchall()
            ]
        self.assertNotIn('username', columns)


if __name__ == '__main__':
    unittest.main()
