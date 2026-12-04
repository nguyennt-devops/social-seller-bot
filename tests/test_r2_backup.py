import gzip
import hashlib
import os
import sqlite3
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from app.core.config import Config, load_config
from app.storage.database import Database
from app.storage.r2_backup import (
    R2_LAST_BACKUP_AT_KEY,
    R2BackupWatcher,
    create_sqlite_backup_gz,
    sign_s3_put_headers,
)


class R2BackupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / 'shopmail.db'
        connection = sqlite3.connect(str(self.db_path))
        connection.execute('PRAGMA journal_mode=WAL')
        connection.execute('CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)')
        connection.execute("INSERT INTO items (name) VALUES ('alpha'), ('beta')")
        connection.commit()
        connection.close()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_create_sqlite_backup_gz_produces_valid_restorable_db(self) -> None:
        gz_path = Path(self.temp.name) / 'out.db.gz'
        size_bytes, sha256_hex = create_sqlite_backup_gz(self.db_path, gz_path)

        self.assertEqual(size_bytes, gz_path.stat().st_size)
        self.assertEqual(sha256_hex, hashlib.sha256(gz_path.read_bytes()).hexdigest())
        self.assertFalse(gz_path.with_suffix('.tmp.db').exists())

        restored = Path(self.temp.name) / 'restored.db'
        restored.write_bytes(gzip.decompress(gz_path.read_bytes()))
        con = sqlite3.connect(str(restored))
        try:
            self.assertEqual(con.execute('PRAGMA quick_check(1)').fetchone(), ('ok',))
            rows = con.execute('SELECT name FROM items ORDER BY id').fetchall()
            self.assertEqual(rows, [('alpha',), ('beta',)])
        finally:
            con.close()

    def test_sign_s3_put_headers_formats_sigv4_for_r2(self) -> None:
        headers = sign_s3_put_headers(
            host='acct123.r2.cloudflarestorage.com',
            canonical_uri='/my-bucket/backups/shopmail-20261205-020000.db.gz',
            access_key_id='AKIA_TEST_KEY',
            secret_access_key='SECRET_TEST_KEY',
            payload_sha256='a' * 64,
            content_length=1234,
            now=datetime(2026, 12, 5, 2, 0, 0, tzinfo=UTC),
        )
        self.assertEqual(headers['Host'], 'acct123.r2.cloudflarestorage.com')
        self.assertEqual(headers['x-amz-date'], '20261205T020000Z')
        self.assertEqual(headers['x-amz-content-sha256'], 'a' * 64)
        self.assertEqual(headers['Content-Length'], '1234')
        self.assertTrue(
            headers['Authorization'].startswith(
                'AWS4-HMAC-SHA256 Credential=AKIA_TEST_KEY/20261205/auto/s3/aws4_request, '
                'SignedHeaders=content-type;host;x-amz-content-sha256;x-amz-date, Signature='
            )
        )
        self.assertNotIn('SECRET_TEST_KEY', headers['Authorization'])

    async def test_watcher_run_once_uploads_gzip_and_verifies_payload(self) -> None:
        captured: dict[str, object] = {}

        class FakeResponse:
            status = 200

            async def text(self) -> str:
                return ''

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        class FakeSession:
            def put(self, url, *, headers, data):
                captured['url'] = url
                captured['headers'] = dict(headers)
                captured['data'] = data
                return FakeResponse()

        class CollectingSession(FakeSession):
            def put(self, url, *, headers, data):
                captured['url'] = url
                captured['headers'] = dict(headers)

                class ReadingResponse(FakeResponse):
                    async def __aenter__(self_inner):
                        chunks = [chunk async for chunk in data]
                        captured['body'] = b''.join(chunks)
                        return self_inner

                return ReadingResponse()

        config = Config(
            bot_token='123:test',
            admin_ids=frozenset({1}),
            database_path=str(self.db_path),
            r2_backup_enabled=True,
            r2_account_id='acct123',
            r2_bucket='shop-backups',
            r2_access_key_id='key123',
            r2_secret_access_key='sec456',
            r2_backup_prefix='backups',
            r2_backup_interval_hours=5,
        )
        watcher = R2BackupWatcher(config, initial_delay=0)
        result = await watcher.run_once(session=CollectingSession())

        self.assertRegex(
            str(captured['url']),
            r'^https://acct123\.r2\.cloudflarestorage\.com/shop-backups/backups/shopmail-\d{8}-\d{6}\.db\.gz$',
        )
        body = bytes(captured['body'])
        self.assertEqual(result['size_bytes'], len(body))
        self.assertEqual(result['sha256'], hashlib.sha256(body).hexdigest())

        restored = Path(self.temp.name) / 'from_r2.db'
        restored.write_bytes(gzip.decompress(body))
        con = sqlite3.connect(str(restored))
        try:
            self.assertEqual(con.execute('SELECT COUNT(*) FROM items').fetchone(), (2,))
        finally:
            con.close()

    def test_config_requires_r2_credentials_when_enabled(self) -> None:
        env = {
            'BOT_TOKEN': '123456:ABCDEF',
            'ADMIN_IDS': '1',
            'DB_PATH': str(self.db_path),
            'R2_BACKUP_ENABLED': 'true',
        }
        with patch.dict(os.environ, env, clear=True), patch('app.core.config.load_dotenv'):
            with self.assertRaises(ValueError):
                load_config()

        env.update(
            {
                'R2_ACCOUNT_ID': 'acct123',
                'R2_BUCKET': 'shop-backups',
                'R2_ACCESS_KEY_ID': 'key123',
                'R2_SECRET_ACCESS_KEY': 'sec456',
                'R2_BACKUP_INTERVAL_HOURS': '5',
            }
        )
        with patch.dict(os.environ, env, clear=True), patch('app.core.config.load_dotenv'):
            cfg = load_config()
        self.assertTrue(cfg.r2_backup_enabled)
        self.assertEqual(cfg.r2_backup_interval_hours, 5)
        self.assertEqual(cfg.r2_bucket, 'shop-backups')

    async def test_watcher_persists_last_backup_time_and_resumes_schedule_across_restarts(
        self,
    ) -> None:
        db = Database(str(Path(self.temp.name) / 'persisted.db'))
        await db.initialize()

        class OkSession:
            def put(self, url, *, headers, data):
                class OkResponse:
                    status = 200

                    async def __aenter__(self_inner):
                        async for _ in data:
                            pass
                        return self_inner

                    async def __aexit__(self_inner, *args):
                        return False

                return OkResponse()

        config = Config(
            bot_token='123:test',
            admin_ids=frozenset({1}),
            database_path=db.path,
            r2_backup_enabled=True,
            r2_account_id='acct123',
            r2_bucket='shop-backups',
            r2_access_key_id='key123',
            r2_secret_access_key='sec456',
            r2_backup_interval_hours=5,
        )
        watcher = R2BackupWatcher(config, database=db, initial_delay=30.0)
        self.assertEqual(await watcher.next_delay_seconds(), 30.0)

        await watcher.run_once(session=OkSession())

        saved = int((await db.get_settings())[R2_LAST_BACKUP_AT_KEY])
        restarted = R2BackupWatcher(config, database=db, initial_delay=30.0)
        remaining = await restarted.next_delay_seconds(now=saved + 3600)
        self.assertEqual(remaining, 4 * 3600)

        overdue = await restarted.next_delay_seconds(now=saved + 6 * 3600)
        self.assertEqual(overdue, 30.0)


if __name__ == '__main__':
    unittest.main()
