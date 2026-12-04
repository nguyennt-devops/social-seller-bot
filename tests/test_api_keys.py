import asyncio
import tempfile
import unittest
from pathlib import Path

from cryptography.fernet import Fernet

from app.core.api_keys import hash_api_key
from app.core.errors import ShopError
from app.storage.database import Database


class FixedApiKeyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Database(str(Path(self.temp.name) / 'shop.db'))
        await self.database.initialize()
        for user_id in (1, 2):
            await self.database.ensure_user(user_id, f'user{user_id}', f'Customer {user_id}')

    async def asyncTearDown(self):
        self.temp.cleanup()

    async def test_concurrent_first_access_assigns_only_one_key_per_user(self):
        keys = await asyncio.gather(*(self.database.get_or_create_api_key(1) for _ in range(8)))
        self.assertEqual(len(set(keys)), 1)
        self.assertRegex(keys[0], r'^sk_[A-Za-z0-9_-]{43}$')
        self.assertNotEqual(await self.database.get_or_create_api_key(2), keys[0])
        async with self.database.connect() as connection:
            rows = await (await connection.execute('SELECT * FROM api_keys')).fetchall()
            self.assertEqual(len(list(rows)), 2)

    async def test_restart_retains_key_without_rewriting_it(self):
        key = await self.database.get_or_create_api_key(1)
        async with self.database.connect() as connection:
            before = dict(
                await (
                    await connection.execute('SELECT * FROM api_keys WHERE user_id=1')
                ).fetchone()
            )
        reopened = Database(self.database.path)
        await reopened.initialize()
        await reopened.ensure_user(1, 'changed_username', 'Changed Name')
        self.assertEqual(await reopened.get_or_create_api_key(1), key)
        self.assertEqual((await reopened.api_user(hash_api_key(key)))['user_id'], 1)
        async with reopened.connect() as connection:
            after = dict(
                await (
                    await connection.execute('SELECT * FROM api_keys WHERE user_id=1')
                ).fetchone()
            )
        self.assertEqual(before, after)
        self.assertNotIn(key, str(before))

    async def test_missing_encryption_file_fails_without_reissuing_keys(self):
        key = await self.database.get_or_create_api_key(1)
        secret = self.database.api_key_path.read_bytes()
        self.database.api_key_path.unlink()
        reopened = Database(self.database.path)
        with self.assertRaisesRegex(RuntimeError, 'encryption file is missing'):
            await reopened.initialize()
        self.assertFalse(self.database.api_key_path.exists())
        self.database.api_key_path.write_bytes(secret)
        await reopened.initialize()
        self.assertEqual(await reopened.get_or_create_api_key(1), key)

    async def test_wrong_encryption_file_fails_without_reissuing_keys(self):
        key = await self.database.get_or_create_api_key(1)
        secret = self.database.api_key_path.read_bytes()
        self.database.api_key_path.write_bytes(Fernet.generate_key())
        reopened = Database(self.database.path)
        with self.assertRaisesRegex(RuntimeError, 'Cannot decrypt API key'):
            await reopened.initialize()
        self.database.api_key_path.write_bytes(secret)
        await reopened.initialize()
        self.assertEqual(await reopened.get_or_create_api_key(1), key)

    async def test_corrupted_ciphertext_never_silently_changes_key(self):
        key = await self.database.get_or_create_api_key(1)
        async with self.database.connect() as connection:
            await connection.execute("UPDATE api_keys SET key_ciphertext='damaged' WHERE user_id=1")
            await connection.commit()
        with self.assertRaisesRegex(RuntimeError, 'Cannot decrypt API key'):
            await self.database.get_or_create_api_key(1)
        self.assertEqual((await self.database.api_user(hash_api_key(key)))['user_id'], 1)

    async def test_hash_only_schema_upgrades_once_without_changing_wallet_or_orders(self):
        old_key = 'sk_live_' + 'a' * 43
        topup = await self.database.create_topup(1, 20000)
        await self.database.process_topup(topup['id'], 999, True)
        async with self.database.connect() as connection:
            await connection.execute('DROP TABLE api_keys')
            await connection.execute("""CREATE TABLE api_keys (
                user_id INTEGER PRIMARY KEY REFERENCES users(user_id), key_hash TEXT NOT NULL UNIQUE,
                created_at INTEGER NOT NULL
            )""")
            await connection.execute(
                'INSERT INTO api_keys VALUES(?,?,?)', (1, hash_api_key(old_key), 123)
            )
            await connection.commit()
        reopened = Database(self.database.path)
        await reopened.initialize()
        key = await reopened.get_or_create_api_key(1)
        self.assertRegex(key, r'^sk_[A-Za-z0-9_-]{43}$')
        for _ in range(3):
            self.assertEqual(await reopened.get_or_create_api_key(1), key)
        with self.assertRaises(ShopError):
            await reopened.api_user(hash_api_key(old_key))
        self.assertEqual((await reopened.user(1))['balance'], 20000)
        self.assertEqual(await reopened.history(1), [])


if __name__ == '__main__':
    unittest.main()
