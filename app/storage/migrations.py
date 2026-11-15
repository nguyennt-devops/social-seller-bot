from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING

import aiosqlite

from app.constants import TOPUP_TTL_SECONDS
from app.inventory.formats import DEFAULT_PRODUCT_FORMAT
from app.inventory.models import INVENTORY_FIELDS
from app.storage.schema import BASE_SCHEMA_SQL, INVENTORY_CREATE_SQL, INVENTORY_INDEX_SQL

if TYPE_CHECKING:
    from app.storage.database import Database


class SchemaMigrations:
    """Upgrade existing databases without changing issued identifiers or order data."""

    def __init__(self, database: Database):
        self.database = database

    async def apply(self):
        async with self.database.connect() as conn:
            await conn.executescript(BASE_SCHEMA_SQL)
            await self._init_user_language(conn)
            await self._migrate_quote_quantity(conn)
            await self._init_inventory(conn)
            await self._init_topup_references(conn)
            await conn.execute(
                'CREATE INDEX IF NOT EXISTS idx_pay2s_topup ON pay2s_transactions(topup_id)'
            )
            await conn.execute(
                'CREATE INDEX IF NOT EXISTS idx_pay2s_reference ON pay2s_transactions(reference COLLATE NOCASE)'
            )
            await self._init_topup_expiry(conn)
            await self._init_topup_methods(conn)
            await self._init_settings(conn)
            await self._init_product_formats(conn)
            await self._init_product_types(conn)
            await self._init_order_ids(conn)
            await self.database._init_api_keys(conn)
            await conn.commit()

    async def _init_topup_methods(self, conn: aiosqlite.Connection):
        columns = {
            row['name']
            for row in await (await conn.execute('PRAGMA table_info(topups)')).fetchall()
        }
        if 'method' not in columns:
            await conn.execute("ALTER TABLE topups ADD COLUMN method TEXT NOT NULL DEFAULT 'bank'")
        if 'usdt_amount' not in columns:
            await conn.execute('ALTER TABLE topups ADD COLUMN usdt_amount TEXT')
        if 'exchange_rate' not in columns:
            await conn.execute('ALTER TABLE topups ADD COLUMN exchange_rate INTEGER')
        if 'usdt_wallet' not in columns:
            await conn.execute('ALTER TABLE topups ADD COLUMN usdt_wallet TEXT')
        if 'bank_account' not in columns:
            await conn.execute('ALTER TABLE topups ADD COLUMN bank_account TEXT')
        if 'bank_gateway' not in columns:
            await conn.execute('ALTER TABLE topups ADD COLUMN bank_gateway TEXT')
        await conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_usdt_match ON topups(method, usdt_amount, created_at)'
        )

    async def _init_settings(self, conn: aiosqlite.Connection):
        await conn.execute(
            """CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at INTEGER NOT NULL
            )"""
        )
        await conn.execute(
            "INSERT OR IGNORE INTO settings(key, value, updated_at) VALUES('usdt_vnd_rate', '26000', ?)",
            (int(time.time()),),
        )

    async def _init_product_types(self, conn: aiosqlite.Connection):
        product_columns = {
            row['name']
            for row in await (await conn.execute('PRAGMA table_info(products)')).fetchall()
        }
        if 'product_type' not in product_columns:
            await conn.execute(
                "ALTER TABLE products ADD COLUMN product_type TEXT NOT NULL DEFAULT 'default'"
            )
        if 'deleted_at' not in product_columns:
            await conn.execute('ALTER TABLE products ADD COLUMN deleted_at INTEGER')
        inventory_columns = {
            row['name']
            for row in await (await conn.execute('PRAGMA table_info(inventory)')).fetchall()
        }
        if 'product_type' not in inventory_columns:
            await conn.execute(
                "ALTER TABLE inventory ADD COLUMN product_type TEXT NOT NULL DEFAULT 'default'"
            )
            await conn.execute(
                """UPDATE inventory SET product_type=COALESCE(
                    (SELECT product_type FROM products WHERE products.id=inventory.product_id),
                    'default')"""
            )

    async def _init_user_language(self, conn: aiosqlite.Connection):
        columns = {
            row['name'] for row in await (await conn.execute('PRAGMA table_info(users)')).fetchall()
        }
        if 'language' not in columns:
            await conn.execute(
                "ALTER TABLE users ADD COLUMN language TEXT NOT NULL DEFAULT 'vi' "
                "CHECK(language IN ('vi', 'en'))"
            )
            await conn.commit()

    async def _init_topup_references(self, conn: aiosqlite.Connection):
        columns = {
            row['name']
            for row in await (await conn.execute('PRAGMA table_info(topups)')).fetchall()
        }
        if 'reference' not in columns:
            await conn.execute('ALTER TABLE topups ADD COLUMN reference TEXT')
        # Keep previously displayed NAP codes valid for transfers in flight.
        await conn.execute(
            "UPDATE topups SET reference='NAP' || id WHERE reference IS NULL OR reference=''"
        )
        await conn.execute(
            'CREATE UNIQUE INDEX IF NOT EXISTS idx_topups_reference ON topups(reference COLLATE NOCASE)'
        )
        receipt_columns = {
            row['name']
            for row in await (
                await conn.execute('PRAGMA table_info(pay2s_transactions)')
            ).fetchall()
        }
        if 'reference' not in receipt_columns:
            await conn.execute('ALTER TABLE pay2s_transactions ADD COLUMN reference TEXT')
            await conn.execute("""UPDATE pay2s_transactions SET reference=COALESCE(
                (SELECT reference FROM topups WHERE topups.id=pay2s_transactions.topup_id),
                'NAP' || topup_id) WHERE topup_id IS NOT NULL""")

    async def _init_topup_expiry(self, conn: aiosqlite.Connection):
        columns = {
            row['name']
            for row in await (await conn.execute('PRAGMA table_info(topups)')).fetchall()
        }
        schema = await (
            await conn.execute("SELECT sql FROM sqlite_master WHERE name='topups'")
        ).fetchone()
        old_minimum = schema is not None and re.search(
            r'amount\s+BETWEEN\s+20000\s+AND\s+10000000', schema['sql'], re.IGNORECASE
        )
        if 'expires_at' not in columns or old_minimum:
            # Preserve historical deadlines and AUTOINCREMENT sequence (including deleted IDs).
            seq = await (
                await conn.execute("SELECT seq FROM sqlite_sequence WHERE name='topups'")
            ).fetchone()
            await conn.execute("""CREATE TABLE topups_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                reference TEXT,
                user_id INTEGER NOT NULL REFERENCES users(user_id),
                amount INTEGER NOT NULL CHECK(amount BETWEEN 10000 AND 10000000),
                status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected','expired')),
                created_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL,
                processed_at INTEGER,
                processed_by INTEGER
            )""")
            expiry = 'expires_at' if 'expires_at' in columns else 'created_at+?'
            await conn.execute(
                f"""INSERT INTO topups_new
                (id,reference,user_id,amount,status,created_at,expires_at,processed_at,processed_by)
                SELECT id,reference,user_id,amount,status,created_at,{expiry},processed_at,processed_by FROM topups
            """,
                () if 'expires_at' in columns else (TOPUP_TTL_SECONDS,),
            )
            await conn.execute('DROP TABLE topups')
            await conn.execute('ALTER TABLE topups_new RENAME TO topups')
            if seq:
                await conn.execute(
                    "UPDATE sqlite_sequence SET seq=MAX(seq,?) WHERE name='topups'", (seq['seq'],)
                )
            await conn.execute(
                'CREATE UNIQUE INDEX idx_topups_reference ON topups(reference COLLATE NOCASE)'
            )
            await conn.execute('CREATE INDEX idx_topups_pending ON topups(status, user_id)')
        await self.database._expire_topups(conn, int(time.time()))

    async def _init_product_formats(self, conn: aiosqlite.Connection):
        for table in ('products', 'orders'):
            columns = {
                row['name']
                for row in await (await conn.execute(f'PRAGMA table_info({table})')).fetchall()
            }
            if 'format' not in columns:
                await conn.execute(
                    f"ALTER TABLE {table} ADD COLUMN format TEXT NOT NULL DEFAULT '{DEFAULT_PRODUCT_FORMAT}'"
                )

    async def _migrate_quote_quantity(self, conn: aiosqlite.Connection):
        schema = await (
            await conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='quotes'")
        ).fetchone()
        if schema is None or not re.search(
            r'quantity\s+BETWEEN\s+1\s+AND\s+100', schema['sql'], re.IGNORECASE
        ):
            return
        # Rebuild the old CHECK constraint without changing quote tokens
        # referenced by paid orders. Foreign keys are checked before commit.
        await conn.execute('PRAGMA foreign_keys=OFF')
        try:
            await conn.execute('BEGIN IMMEDIATE')
            await conn.execute("""CREATE TABLE quotes_new (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(user_id),
                product_id INTEGER NOT NULL REFERENCES products(id),
                quantity INTEGER NOT NULL CHECK(quantity >= 1),
                unit_price INTEGER NOT NULL,
                expires_at INTEGER NOT NULL
            )""")
            await conn.execute("""INSERT INTO quotes_new(token, user_id, product_id, quantity, unit_price, expires_at)
                SELECT token, user_id, product_id, quantity, unit_price, expires_at FROM quotes""")
            await conn.execute('DROP TABLE quotes')
            await conn.execute('ALTER TABLE quotes_new RENAME TO quotes')
            if await (await conn.execute('PRAGMA foreign_key_check')).fetchone() is not None:
                raise RuntimeError('Quote migration failed foreign key validation')
            await conn.commit()
        except BaseException:
            await conn.rollback()
            raise
        finally:
            await conn.execute('PRAGMA foreign_keys=ON')

    async def _init_order_ids(self, conn: aiosqlite.Connection):
        columns = {
            row['name']
            for row in await (await conn.execute('PRAGMA table_info(orders)')).fetchall()
        }
        if 'order_id' not in columns:
            if 'order_code' in columns:
                # Preserve previously issued ORD identifiers and all links.
                await conn.execute('ALTER TABLE orders RENAME COLUMN order_code TO order_id')
            else:
                await conn.execute('ALTER TABLE orders ADD COLUMN order_id TEXT')
        await conn.execute('DROP INDEX IF EXISTS idx_orders_code')
        await conn.execute(
            'CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_order_id ON orders(order_id)'
        )
        missing = await (
            await conn.execute(
                "SELECT id, created_at FROM orders WHERE order_id IS NULL OR order_id='' ORDER BY id"
            )
        ).fetchall()
        for row in missing:
            code = await self.database._available_order_id(conn, row['created_at'])
            await conn.execute('UPDATE orders SET order_id=? WHERE id=?', (code, row['id']))

    async def _init_inventory(self, conn: aiosqlite.Connection):
        # Keep the complete previous table as an archive: extra has no defined
        # structure, so it must not be guessed into token/2FA/password columns.
        await conn.execute('BEGIN IMMEDIATE')
        columns = {
            row['name']
            for row in await (await conn.execute('PRAGMA table_info(inventory)')).fetchall()
        }
        if not columns:
            await conn.execute(INVENTORY_CREATE_SQL)
        elif 'login' in columns and 'username' not in columns:
            await conn.execute('ALTER TABLE inventory RENAME TO inventory_legacy_v1')
            await conn.execute(INVENTORY_CREATE_SQL)
            await conn.execute("""
                INSERT INTO inventory(id, product_id, username, password, email, order_id)
                SELECT id, product_id, login, password, login, order_id FROM inventory_legacy_v1
            """)
            # This index moved to the archived table during RENAME.
            await conn.execute('DROP INDEX IF EXISTS idx_inventory_stock')
        elif not set(INVENTORY_FIELDS).issubset(columns):
            raise RuntimeError('Unsupported inventory schema; migrate it before starting the bot')
        info = list(await (await conn.execute('PRAGMA table_info(inventory)')).fetchall())
        recovery_column = next(row for row in info if row['name'] == 'recovery_password')
        if recovery_column['notnull']:
            await conn.execute(
                INVENTORY_CREATE_SQL.replace(
                    'CREATE TABLE inventory (', 'CREATE TABLE inventory_nullable ('
                )
            )
            column_names = ', '.join(['id', 'product_id', *INVENTORY_FIELDS, 'order_id'])
            await conn.execute(
                f'INSERT INTO inventory_nullable({column_names}) SELECT {column_names} FROM inventory'
            )
            await conn.execute('DROP TABLE inventory')
            await conn.execute('ALTER TABLE inventory_nullable RENAME TO inventory')
        for statement in INVENTORY_INDEX_SQL:
            await conn.execute(statement)
