import asyncio
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from string import Formatter

from app.core.i18n import ENGLISH, current_language, translate, using_language
from app.storage.database import Database


class LanguageTests(unittest.IsolatedAsyncioTestCase):
    async def test_old_users_default_to_vietnamese_without_changing_wallet(self):
        with tempfile.TemporaryDirectory() as temp:
            path = str(Path(temp) / 'legacy.db')
            connection = sqlite3.connect(path)
            try:
                connection.execute("""CREATE TABLE users (
                    user_id INTEGER PRIMARY KEY, username TEXT NOT NULL,
                    full_name TEXT NOT NULL, balance INTEGER NOT NULL DEFAULT 0,
                    total_topup INTEGER NOT NULL DEFAULT 0, total_spent INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL
                )""")
                connection.execute(
                    "INSERT INTO users VALUES(1, 'customer', 'Customer', 500, 1000, 500, 1)"
                )
                connection.commit()
            finally:
                connection.close()
            database = Database(path)
            await database.initialize()
            user = await database.user(1)
            self.assertEqual(user['language'], 'vi')
            self.assertEqual(
                (user['balance'], user['total_topup'], user['total_spent']), (500, 1000, 500)
            )
            await database.set_language(1, 'en')
            await database.initialize()
            await database.ensure_user(1, 'new_username', 'New Name')
            self.assertEqual((await database.user(1))['language'], 'en')
            with self.assertRaises(sqlite3.IntegrityError):
                # Invalid values must also be rejected by SQLite, independently of the UI.
                async with database.connect() as connection:
                    await connection.execute("UPDATE users SET language='fr' WHERE user_id=1")

    async def test_language_context_is_isolated_between_concurrent_requests(self):
        async def request(language):
            with using_language(language):
                await asyncio.sleep(0)
                return translate('Xem Số Dư')

        self.assertEqual(
            await asyncio.gather(request('en'), request('vi')),
            ['Check Balance', 'Xem Số Dư'],
        )
        self.assertEqual(current_language.get(), 'vi')

    def test_translations_preserve_template_fields_and_telegram_commands(self):
        formatter = Formatter()

        def fields(text):
            return {field for _, field, _, _ in formatter.parse(text) if field}

        for source, translation in ENGLISH.items():
            with self.subTest(source=source):
                self.assertEqual(fields(source), fields(translation))
                self.assertEqual(
                    re.findall(r'(?<![\w<])/[a-z]+\b', source),
                    re.findall(r'(?<![\w<])/[a-z]+\b', translation),
                )
