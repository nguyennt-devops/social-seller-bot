import asyncio
import tempfile
import unittest
from pathlib import Path

from cryptography.fernet import Fernet

from app.api_keys import hash_api_key
from app.errors import ShopError
from app.storage.database import Database


class FixedApiKeyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Database(str(Path(self.temp.name) / 'shop.db'))
        await self.db.init()
        for user_id in (1, 2):
            await self.db.ensure_user(user_id, f'user{user_id}', f'Customer {user_id}')

    async def asyncTearDown(self):
        self.temp.cleanup()

    async def test_concurrent_first_access_assigns_only_one_key_per_user(self):
        keys = await asyncio.gather(*(self.db.get_or_create_api_key(1) for _ in range(8)))
        self.assertEqual(len(set(keys)), 1)
        self.assertRegex(keys[0], r'^sk_[A-Za-z0-9_-]{43}$')
        self.assertNotEqual(await self.db.get_or_create_api_key(2), keys[0])
        async with self.db.connect() as conn:
            rows = await (await conn.execute('SELECT * FROM api_keys')).fetchall()
            self.assertEqual(len(list(rows)), 2)

    async def test_restart_retains_key_without_rewriting_it(self):
        key = await self.db.get_or_create_api_key(1)
        async with self.db.connect() as conn:
            before = dict(
                await (await conn.execute('SELECT * FROM api_keys WHERE user_id=1')).fetchone()
            )
        reopened = Database(self.db.path)
        await reopened.init()
        await reopened.ensure_user(1, 'changed_username', 'Changed Name')
        self.assertEqual(await reopened.get_or_create_api_key(1), key)
        self.assertEqual((await reopened.api_user(hash_api_key(key)))['user_id'], 1)
        async with reopened.connect() as conn:
            after = dict(
                await (await conn.execute('SELECT * FROM api_keys WHERE user_id=1')).fetchone()
            )
        self.assertEqual(before, after)
        self.assertNotIn(key, str(before))

    async def test_missing_encryption_file_fails_without_reissuing_keys(self):
        key = await self.db.get_or_create_api_key(1)
        secret = self.db.api_key_path.read_bytes()
        self.db.api_key_path.unlink()
        reopened = Database(self.db.path)
        with self.assertRaisesRegex(RuntimeError, 'encryption file is missing'):
            await reopened.init()
        self.assertFalse(self.db.api_key_path.exists())
        self.db.api_key_path.write_bytes(secret)
        await reopened.init()
        self.assertEqual(await reopened.get_or_create_api_key(1), key)

    async def test_wrong_encryption_file_fails_without_reissuing_keys(self):
        key = await self.db.get_or_create_api_key(1)
        secret = self.db.api_key_path.read_bytes()
        self.db.api_key_path.write_bytes(Fernet.generate_key())
        reopened = Database(self.db.path)
        with self.assertRaisesRegex(RuntimeError, 'Cannot decrypt API key'):
            await reopened.init()
        self.db.api_key_path.write_bytes(secret)
        await reopened.init()
        self.assertEqual(await reopened.get_or_create_api_key(1), key)

    async def test_corrupted_ciphertext_never_silently_changes_key(self):
        key = await self.db.get_or_create_api_key(1)
        async with self.db.connect() as conn:
            await conn.execute("UPDATE api_keys SET key_ciphertext='damaged' WHERE user_id=1")
            await conn.commit()
        with self.assertRaisesRegex(RuntimeError, 'Cannot decrypt API key'):
            await self.db.get_or_create_api_key(1)
        self.assertEqual((await self.db.api_user(hash_api_key(key)))['user_id'], 1)

    async def test_hash_only_schema_upgrades_once_without_changing_wallet_or_orders(self):
        old_key = 'sk_live_' + 'a' * 43
        topup = await self.db.create_topup(1, 20000)
        await self.db.process_topup(topup['id'], 999, True)
        async with self.db.connect() as conn:
            await conn.execute('DROP TABLE api_keys')
            await conn.execute("""CREATE TABLE api_keys (
                user_id INTEGER PRIMARY KEY REFERENCES users(user_id), key_hash TEXT NOT NULL UNIQUE,
                created_at INTEGER NOT NULL
            )""")
            await conn.execute(
                'INSERT INTO api_keys VALUES(?,?,?)', (1, hash_api_key(old_key), 123)
            )
            await conn.commit()
        reopened = Database(self.db.path)
        await reopened.init()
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
