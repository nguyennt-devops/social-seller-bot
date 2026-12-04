from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING

import aiosqlite

from app.core.config import DATABASE_CONFIG_PREFIX
from app.core.constants import TOPUP_TTL_SECONDS
from app.inventory.formats import DEFAULT_PRODUCT_FORMAT
from app.inventory.models import INVENTORY_FIELDS
from app.storage.announcements_repo import initialize_announcement_schema
from app.storage.customers_repo import initialize_customer_schema
from app.storage.restocks_repo import initialize_restock_schema
from app.storage.schema import BASE_SCHEMA_SQL, INVENTORY_CREATE_SQL, INVENTORY_INDEX_SQL
from app.storage.settings_repo import DEFAULT_INVENTORY_IMPORT_MAX_MB, INVENTORY_IMPORT_MAX_MB_KEY

if TYPE_CHECKING:
    from app.storage.database import Database


class SchemaMigrations:
    """Upgrade existing databases without changing issued identifiers or order data."""

    def __init__(self, database: Database):
        self.database = database

    async def apply(self):
        async with self.database.connect() as connection:
            await connection.executescript(BASE_SCHEMA_SQL)
            await self._allow_zero_amount_orders(connection)
            await self._init_user_language(connection)
            await self._migrate_quote_quantity(connection)
            await self._init_inventory(connection)
            await self._init_topup_references(connection)
            await connection.execute(
                'CREATE INDEX IF NOT EXISTS idx_pay2s_topup ON pay2s_transactions(topup_id)'
            )
            await connection.execute(
                'CREATE INDEX IF NOT EXISTS idx_pay2s_reference ON pay2s_transactions(reference COLLATE NOCASE)'
            )
            await self._init_topup_expiry(connection)
            await self._init_topup_methods(connection)
            await self._init_settings(connection)
            await self._init_product_formats(connection)
            await self._init_product_and_inventory_columns(connection)
            await self._init_order_ids(connection)
            await self.database._init_api_keys(connection)
            await initialize_restock_schema(connection)
            await initialize_announcement_schema(connection)
            await initialize_customer_schema(connection)
            await connection.commit()

    async def _allow_zero_amount_orders(self, connection: aiosqlite.Connection):
        await connection.execute('PRAGMA foreign_keys=OFF')
        try:
            await connection.execute('BEGIN IMMEDIATE')
            schema = await (
                await connection.execute(
                    "SELECT sql FROM sqlite_schema WHERE type='table' AND name='orders'"
                )
            ).fetchone()
            original = schema['sql']
            replacement = re.sub(
                r'CHECK\s*\(\s*amount\s*>\s*0\s*\)', 'CHECK(amount >= 0)', original, flags=re.I
            )
            if original != replacement:
                objects = await (
                    await connection.execute(
                        "SELECT sql FROM sqlite_schema WHERE tbl_name='orders' AND type IN ('index','trigger') AND sql IS NOT NULL"
                    )
                ).fetchall()
                await connection.execute(
                    re.sub(
                        r'^CREATE TABLE\s+(?:IF NOT EXISTS\s+)?["`\[]?orders["`\]]?',
                        'CREATE TABLE orders_rebuild',
                        replacement,
                        count=1,
                        flags=re.I,
                    )
                )
                await connection.execute('INSERT INTO orders_rebuild SELECT * FROM orders')
                await connection.execute("""UPDATE sqlite_sequence SET seq=MAX(seq,
                    COALESCE((SELECT seq FROM sqlite_sequence WHERE name='orders'), 0))
                    WHERE name='orders_rebuild'""")
                await connection.execute('DROP TABLE orders')
                await connection.execute('ALTER TABLE orders_rebuild RENAME TO orders')
                for item in objects:
                    await connection.execute(item['sql'])
                if await (await connection.execute('PRAGMA foreign_key_check')).fetchone():
                    raise RuntimeError('Order migration violated foreign keys')
            await connection.commit()
        except BaseException:
            await connection.rollback()
            raise
        finally:
            await connection.execute('PRAGMA foreign_keys=ON')

    async def _init_topup_methods(self, connection: aiosqlite.Connection):
        columns = {
            row['name']
            for row in await (await connection.execute('PRAGMA table_info(topups)')).fetchall()
        }
        if 'method' not in columns:
            await connection.execute(
                "ALTER TABLE topups ADD COLUMN method TEXT NOT NULL DEFAULT 'bank'"
            )
        if 'usdt_amount' not in columns:
            await connection.execute('ALTER TABLE topups ADD COLUMN usdt_amount TEXT')
        if 'exchange_rate' not in columns:
            await connection.execute('ALTER TABLE topups ADD COLUMN exchange_rate INTEGER')
        if 'usdt_wallet' not in columns:
            await connection.execute('ALTER TABLE topups ADD COLUMN usdt_wallet TEXT')
        if 'bank_account' not in columns:
            await connection.execute('ALTER TABLE topups ADD COLUMN bank_account TEXT')
        if 'bank_gateway' not in columns:
            await connection.execute('ALTER TABLE topups ADD COLUMN bank_gateway TEXT')
        await connection.execute(
            'CREATE INDEX IF NOT EXISTS idx_usdt_match ON topups(method, usdt_amount, created_at)'
        )

    async def _init_settings(self, connection: aiosqlite.Connection):
        prefix_length = len(DATABASE_CONFIG_PREFIX)
        # The original keys took precedence over their prefixed copies.
        await connection.execute(
            """INSERT INTO settings(key, value, updated_at)
            SELECT ? || key, value, updated_at FROM settings WHERE substr(key, 1, ?) <> ?
            ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
            (DATABASE_CONFIG_PREFIX, prefix_length, DATABASE_CONFIG_PREFIX),
        )
        await connection.execute(
            'DELETE FROM settings WHERE substr(key, 1, ?) <> ?',
            (prefix_length, DATABASE_CONFIG_PREFIX),
        )
        stamp = int(time.time())
        await connection.executemany(
            'INSERT OR IGNORE INTO settings(key, value, updated_at) VALUES(?, ?, ?)',
            (
                (DATABASE_CONFIG_PREFIX + 'usdt_vnd_rate', '26000', stamp),
                (
                    DATABASE_CONFIG_PREFIX + INVENTORY_IMPORT_MAX_MB_KEY,
                    str(DEFAULT_INVENTORY_IMPORT_MAX_MB),
                    stamp,
                ),
            ),
        )

    async def _init_product_and_inventory_columns(self, connection: aiosqlite.Connection):
        product_columns = {
            row['name']
            for row in await (await connection.execute('PRAGMA table_info(products)')).fetchall()
        }
        if 'product_type' not in product_columns:
            await connection.execute(
                "ALTER TABLE products ADD COLUMN product_type TEXT NOT NULL DEFAULT 'default'"
            )
        if 'deleted_at' not in product_columns:
            await connection.execute('ALTER TABLE products ADD COLUMN deleted_at INTEGER')
        if 'cookie' in product_columns:
            legacy_cookie = await (
                await connection.execute('SELECT 1 FROM products WHERE cookie IS NOT NULL LIMIT 1')
            ).fetchone()
            if legacy_cookie is None:
                await connection.execute('ALTER TABLE products DROP COLUMN cookie')
        inventory_columns = {
            row['name']
            for row in await (await connection.execute('PRAGMA table_info(inventory)')).fetchall()
        }
        if 'product_type' not in inventory_columns:
            await connection.execute(
                "ALTER TABLE inventory ADD COLUMN product_type TEXT NOT NULL DEFAULT 'default'"
            )
            await connection.execute(
                """UPDATE inventory SET product_type=COALESCE(
                    (SELECT product_type FROM products WHERE products.id=inventory.product_id),
                    'default')"""
            )

    async def _init_user_language(self, connection: aiosqlite.Connection):
        columns = {
            row['name']
            for row in await (await connection.execute('PRAGMA table_info(users)')).fetchall()
        }
        if 'language' not in columns:
            await connection.execute(
                "ALTER TABLE users ADD COLUMN language TEXT NOT NULL DEFAULT 'vi' "
                "CHECK(language IN ('vi', 'en'))"
            )
            await connection.commit()

    async def _init_topup_references(self, connection: aiosqlite.Connection):
        columns = {
            row['name']
            for row in await (await connection.execute('PRAGMA table_info(topups)')).fetchall()
        }
        if 'reference' not in columns:
            await connection.execute('ALTER TABLE topups ADD COLUMN reference TEXT')
        # Keep previously displayed NAP codes valid for transfers in flight.
        await connection.execute(
            "UPDATE topups SET reference='NAP' || id WHERE reference IS NULL OR reference=''"
        )
        await connection.execute(
            'CREATE UNIQUE INDEX IF NOT EXISTS idx_topups_reference ON topups(reference COLLATE NOCASE)'
        )
        receipt_columns = {
            row['name']
            for row in await (
                await connection.execute('PRAGMA table_info(pay2s_transactions)')
            ).fetchall()
        }
        if 'reference' not in receipt_columns:
            await connection.execute('ALTER TABLE pay2s_transactions ADD COLUMN reference TEXT')
            await connection.execute("""UPDATE pay2s_transactions SET reference=COALESCE(
                (SELECT reference FROM topups WHERE topups.id=pay2s_transactions.topup_id),
                'NAP' || topup_id) WHERE topup_id IS NOT NULL""")

    async def _init_topup_expiry(self, connection: aiosqlite.Connection):
        columns = {
            row['name']
            for row in await (await connection.execute('PRAGMA table_info(topups)')).fetchall()
        }
        schema = await (
            await connection.execute("SELECT sql FROM sqlite_master WHERE name='topups'")
        ).fetchone()
        old_minimum = schema is not None and re.search(
            r'amount\s+BETWEEN\s+20000\s+AND\s+10000000', schema['sql'], re.IGNORECASE
        )
        if 'expires_at' not in columns or old_minimum:
            # Preserve historical deadlines and AUTOINCREMENT sequence (including deleted IDs).
            saved_sequence = await (
                await connection.execute("SELECT seq FROM sqlite_sequence WHERE name='topups'")
            ).fetchone()
            await connection.execute("""CREATE TABLE topups_new (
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
            await connection.execute(
                f"""INSERT INTO topups_new
                (id,reference,user_id,amount,status,created_at,expires_at,processed_at,processed_by)
                SELECT id,reference,user_id,amount,status,created_at,{expiry},processed_at,processed_by FROM topups
            """,
                () if 'expires_at' in columns else (TOPUP_TTL_SECONDS,),
            )
            await connection.execute('DROP TABLE topups')
            await connection.execute('ALTER TABLE topups_new RENAME TO topups')
            if saved_sequence:
                await connection.execute(
                    "UPDATE sqlite_sequence SET seq=MAX(seq,?) WHERE name='topups'",
                    (saved_sequence['seq'],),
                )
            await connection.execute(
                'CREATE UNIQUE INDEX idx_topups_reference ON topups(reference COLLATE NOCASE)'
            )
            await connection.execute('CREATE INDEX idx_topups_pending ON topups(status, user_id)')
        await self.database.expire_topups(connection, int(time.time()))

    async def _init_product_formats(self, connection: aiosqlite.Connection):
        for table in ('products', 'orders'):
            columns = {
                row['name']
                for row in await (
                    await connection.execute(f'PRAGMA table_info({table})')
                ).fetchall()
            }
            if 'format' not in columns:
                await connection.execute(
                    f"ALTER TABLE {table} ADD COLUMN format TEXT NOT NULL DEFAULT '{DEFAULT_PRODUCT_FORMAT}'"
                )

    async def _migrate_quote_quantity(self, connection: aiosqlite.Connection):
        schema = await (
            await connection.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='quotes'"
            )
        ).fetchone()
        if schema is None or not re.search(
            r'quantity\s+BETWEEN\s+1\s+AND\s+100', schema['sql'], re.IGNORECASE
        ):
            return
        # Rebuild the old CHECK constraint without changing quote tokens
        # referenced by paid orders. Foreign keys are checked before commit.
        await connection.execute('PRAGMA foreign_keys=OFF')
        try:
            await connection.execute('BEGIN IMMEDIATE')
            await connection.execute("""CREATE TABLE quotes_new (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(user_id),
                product_id INTEGER NOT NULL REFERENCES products(id),
                quantity INTEGER NOT NULL CHECK(quantity >= 1),
                unit_price INTEGER NOT NULL,
                expires_at INTEGER NOT NULL
            )""")
            await connection.execute("""INSERT INTO quotes_new(token, user_id, product_id, quantity, unit_price, expires_at)
                SELECT token, user_id, product_id, quantity, unit_price, expires_at FROM quotes""")
            await connection.execute('DROP TABLE quotes')
            await connection.execute('ALTER TABLE quotes_new RENAME TO quotes')
            if await (await connection.execute('PRAGMA foreign_key_check')).fetchone() is not None:
                raise RuntimeError('Quote migration failed foreign key validation')
            await connection.commit()
        except BaseException:
            await connection.rollback()
            raise
        finally:
            await connection.execute('PRAGMA foreign_keys=ON')

    async def _init_order_ids(self, connection: aiosqlite.Connection):
        columns = {
            row['name']
            for row in await (await connection.execute('PRAGMA table_info(orders)')).fetchall()
        }
        if 'order_id' not in columns:
            if 'order_code' in columns:
                # Preserve previously issued ORD identifiers and all links.
                await connection.execute('ALTER TABLE orders RENAME COLUMN order_code TO order_id')
            else:
                await connection.execute('ALTER TABLE orders ADD COLUMN order_id TEXT')
        await connection.execute('DROP INDEX IF EXISTS idx_orders_code')
        await connection.execute(
            'CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_order_id ON orders(order_id)'
        )
        missing = await (
            await connection.execute(
                "SELECT id, created_at FROM orders WHERE order_id IS NULL OR order_id='' ORDER BY id"
            )
        ).fetchall()
        for row in missing:
            code = await self.database._available_order_id(connection, row['created_at'])
            await connection.execute('UPDATE orders SET order_id=? WHERE id=?', (code, row['id']))

    async def _init_inventory(self, connection: aiosqlite.Connection):
        # Keep the complete previous table as an archive: extra has no defined
        # structure, so it must not be guessed into token/2FA/password columns.
        await connection.execute('BEGIN IMMEDIATE')
        columns = {
            row['name']
            for row in await (await connection.execute('PRAGMA table_info(inventory)')).fetchall()
        }
        if not columns:
            await connection.execute(INVENTORY_CREATE_SQL)
        elif 'login' in columns and 'username' not in columns:
            await connection.execute('ALTER TABLE inventory RENAME TO inventory_legacy_v1')
            await connection.execute(INVENTORY_CREATE_SQL)
            await connection.execute("""
                INSERT INTO inventory(id, product_id, username, password, email, order_id)
                SELECT id, product_id, login, password, login, order_id FROM inventory_legacy_v1
            """)
            # This index moved to the archived table during RENAME.
            await connection.execute('DROP INDEX IF EXISTS idx_inventory_stock')
        elif not (set(INVENTORY_FIELDS) - {'cookie'}).issubset(columns):
            raise RuntimeError('Unsupported inventory schema; migrate it before starting the bot')
        info = list(await (await connection.execute('PRAGMA table_info(inventory)')).fetchall())
        recovery_column = next(row for row in info if row['name'] == 'recovery_password')
        if recovery_column['notnull']:
            await connection.execute(
                INVENTORY_CREATE_SQL.replace(
                    'CREATE TABLE inventory (', 'CREATE TABLE inventory_nullable ('
                )
            )
            column_names = ', '.join(
                name
                for name in ('id', 'product_id', *INVENTORY_FIELDS, 'order_id', 'product_type')
                if name in columns
            )
            await connection.execute(
                f'INSERT INTO inventory_nullable({column_names}) SELECT {column_names} FROM inventory'
            )
            await connection.execute('DROP TABLE inventory')
            await connection.execute('ALTER TABLE inventory_nullable RENAME TO inventory')
        elif columns and 'username' in columns and 'cookie' not in columns:
            await connection.execute('ALTER TABLE inventory ADD COLUMN cookie TEXT')
        for statement in INVENTORY_INDEX_SQL:
            await connection.execute(statement)
