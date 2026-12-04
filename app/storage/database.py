from __future__ import annotations

import secrets
import time
from collections.abc import Iterable
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

import aiosqlite

from app.core.api_keys import ApiKeyVault, hash_api_key
from app.core.config import DATABASE_CONFIG_PREFIX, Config
from app.core.constants import (
    API_MAX_QUANTITY,
    BOT_MAX_QUANTITY,
    MAX_TOPUP,
    MIN_TOPUP,
    ORDER_BATCH_SIZE,
    QUOTE_TTL_SECONDS,
    TOPUP_TTL_SECONDS,
    USDT_TOPUP_GRACE_SECONDS,
)
from app.core.errors import ShopError
from app.core.i18n import LANGUAGES
from app.core.identifiers import make_order_id, make_topup_reference
from app.inventory.formats import (
    DEFAULT_PRODUCT_FORMAT,
    ProductFormatError,
    format_fields,
    normalize_format,
    render_accounts,
    validate_account_fields,
    validate_accounts,
)
from app.inventory.models import INVENTORY_FIELDS, InventoryAccount
from app.payments.pay2s_webhook import Pay2STransaction
from app.payments.usdt_watcher import (
    USDT_AMOUNT_SCALE,
    USDT_AMOUNT_SLOTS,
    UsdtTransfer,
    format_usdt_units,
    parse_usdt_units,
    valid_bep20_address,
)
from app.storage.migrations import SchemaMigrations
from app.storage.reconciliation_repo import OPEN_ISSUE
from app.storage.restocks_repo import RESTOCK_NOTIFICATION_THRESHOLD, enqueue_restock
from app.storage.settings_repo import (
    DEFAULT_INVENTORY_IMPORT_MAX_MB,
    INVENTORY_IMPORT_MAX_MB_KEY,
    resolve_payment_settings,
)
from app.storage.usdt_repo import apply_usdt_transfers


class Database:
    """Persist accounts, orders and payments with atomic wallet and stock updates."""

    def __init__(self, path: str):
        self.path = path
        self.api_key_path = Path(path).with_suffix('.api-key')
        self._key_vault: ApiKeyVault | None = None
        self.max_order_bytes = 40 * 1024 * 1024

    @asynccontextmanager
    async def connect(self):
        async with aiosqlite.connect(self.path, timeout=30) as connection:
            connection.row_factory = aiosqlite.Row
            await connection.execute('PRAGMA foreign_keys=ON')
            yield connection

    async def initialize(self):
        await SchemaMigrations(self).apply()

    async def ping(self) -> None:
        async with self.connect() as connection:
            await connection.execute('SELECT 1')

    async def acquire_order_slot(
        self, user_id: int, token: str, limit: int, time_to_live_seconds: int
    ):
        async with self.connect() as connection:
            await connection.execute('BEGIN IMMEDIATE')
            now = int(time.time())
            await connection.execute('DELETE FROM order_processing WHERE expires_at<=?', (now,))
            existing = await (
                await connection.execute(
                    'SELECT 1 FROM order_processing WHERE user_id=?', (user_id,)
                )
            ).fetchone()
            if existing:
                raise ShopError(
                    'Bạn đang có đơn hàng được xử lý. Vui lòng đợi hoàn tất.',
                    'order_in_progress',
                    409,
                )
            count = await (
                await connection.execute('SELECT COUNT(*) FROM order_processing')
            ).fetchone()
            if count[0] >= limit:
                raise ShopError(
                    'Hệ thống đang xử lý đơn hàng khác. Vui lòng thử lại sau.', 'server_busy', 503
                )
            await connection.execute(
                'INSERT INTO order_processing VALUES(?,?,?)',
                (user_id, token, now + time_to_live_seconds),
            )
            await connection.commit()

    async def release_order_slot(self, token: str):
        async with self.connect() as connection:
            await connection.execute('DELETE FROM order_processing WHERE token=?', (token,))
            await connection.commit()

    async def expire_topups(self, connection: aiosqlite.Connection, stamp: int) -> bool:
        expired = await (
            await connection.execute(
                "SELECT 1 FROM topups WHERE status='pending' AND expires_at<=? LIMIT 1",
                (stamp,),
            )
        ).fetchone()
        if expired is None:
            return False
        await connection.execute(
            "UPDATE topups SET status='expired' WHERE status='pending' AND expires_at<=?", (stamp,)
        )
        return True

    async def _available_topup_reference(self, connection: aiosqlite.Connection) -> str:
        for _ in range(100):
            reference = make_topup_reference()
            existing = await (
                await connection.execute(
                    'SELECT 1 FROM topups WHERE reference=? COLLATE NOCASE', (reference,)
                )
            ).fetchone()
            if existing is None:
                return reference
        raise ShopError(
            'Chưa thể tạo mã nạp. Vui lòng thử lại.', 'topup_reference_unavailable', 503
        )

    async def _available_order_id(self, connection: aiosqlite.Connection, created_at: int) -> str:
        for _ in range(100):
            code = make_order_id(created_at)
            existing = await (
                await connection.execute('SELECT 1 FROM orders WHERE order_id=?', (code,))
            ).fetchone()
            if existing is None:
                return code
        raise ShopError('Chưa thể cấp mã đơn. Vui lòng thử lại.', 'order_id_unavailable', 503)

    async def _init_api_keys(self, connection: aiosqlite.Connection):
        columns = {
            row['name']
            for row in await (await connection.execute('PRAGMA table_info(api_keys)')).fetchall()
        }
        if 'key_ciphertext' not in columns:
            await connection.execute('ALTER TABLE api_keys ADD COLUMN key_ciphertext TEXT')
        encrypted = await (
            await connection.execute(
                'SELECT * FROM api_keys WHERE key_ciphertext IS NOT NULL LIMIT 1'
            )
        ).fetchone()
        self._key_vault = ApiKeyVault(self.api_key_path, require_existing=encrypted is not None)
        if encrypted is not None:
            self._read_api_key(encrypted)

    def _read_api_key(self, row: aiosqlite.Row) -> str:
        if self._key_vault is None:
            raise RuntimeError('Database.initialize() must run before reading API keys')
        key = self._key_vault.decrypt(row['key_ciphertext'])
        if not secrets.compare_digest(hash_api_key(key), row['key_hash']):
            raise RuntimeError('Stored API key does not match its authentication hash')
        return key

    async def ensure_user(self, user_id: int, username: str | None, full_name: str):
        async with self.connect() as connection:
            await connection.execute(
                """
                INSERT INTO users(user_id, username, full_name, created_at) VALUES(?,?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET username=excluded.username, full_name=excluded.full_name
            """,
                (user_id, username or '', full_name, int(time.time())),
            )
            await connection.commit()

    async def user(self, user_id: int):
        async with self.connect() as connection:
            return await (
                await connection.execute('SELECT * FROM users WHERE user_id=?', (user_id,))
            ).fetchone()

    async def set_language(self, user_id: int, language: str):
        if language not in LANGUAGES:
            raise ShopError('Ngôn ngữ không hợp lệ.')
        async with self.connect() as connection:
            await connection.execute(
                'UPDATE users SET language=? WHERE user_id=?', (language, user_id)
            )
            await connection.commit()

    async def schedule_message_deletion(self, chat_id: int, message_id: int, delete_at: int):
        async with self.connect() as connection:
            await connection.execute(
                'INSERT OR REPLACE INTO telegram_expiring_messages VALUES(?,?,?)',
                (chat_id, message_id, delete_at),
            )
            await connection.commit()

    async def expiring_messages(self, now: int):
        async with self.connect() as connection:
            return await (
                await connection.execute(
                    'SELECT * FROM telegram_expiring_messages WHERE delete_at<=? ORDER BY delete_at LIMIT 100',
                    (now,),
                )
            ).fetchall()

    async def forget_message_deletion(self, chat_id: int, message_id: int):
        async with self.connect() as connection:
            await connection.execute(
                'DELETE FROM telegram_expiring_messages WHERE chat_id=? AND message_id=?',
                (chat_id, message_id),
            )
            await connection.commit()

    async def products(self, active_only=True, offset=0, limit=10):
        async with self.connect() as connection:
            return list(
                await (
                    await connection.execute(
                        """
                SELECT p.*, COUNT(i.id) AS stock FROM products p
                LEFT JOIN inventory i ON i.product_id=p.id AND i.order_id IS NULL
                WHERE p.deleted_at IS NULL AND (?=0 OR p.active=1) GROUP BY p.id ORDER BY p.id LIMIT ? OFFSET ?
            """,
                        (int(active_only), limit, offset),
                    )
                ).fetchall()
            )

    async def product(self, product_id: int):
        async with self.connect() as connection:
            return await (
                await connection.execute(
                    """
                SELECT p.*, COUNT(i.id) AS stock FROM products p
                LEFT JOIN inventory i ON i.product_id=p.id AND i.order_id IS NULL
                WHERE p.id=? AND p.deleted_at IS NULL GROUP BY p.id
            """,
                    (product_id,),
                )
            ).fetchone()

    async def add_product(
        self,
        name: str,
        description: str,
        price: int,
        format: str = DEFAULT_PRODUCT_FORMAT,
        product_type: str = 'default',
    ):
        if (
            not name.strip()
            or len(name) > 80
            or len(description) > 1000
            or not 1 <= price <= MAX_TOPUP
            or not product_type.strip()
            or len(product_type.strip()) > 80
        ):
            raise ShopError(
                'Tên cần 1–80 ký tự, mô tả tối đa 1.000 ký tự, giá từ 1 đến 10.000.000.'
            )
        try:
            format = normalize_format(format)
        except ProductFormatError as error:
            raise ShopError(str(error)) from error
        async with self.connect() as connection:
            cursor = await connection.execute(
                'INSERT INTO products(name, description, price, format, product_type) VALUES(?,?,?,?,?)',
                (name.strip(), description, price, format, product_type.strip()),
            )
            if cursor.lastrowid is None:
                raise RuntimeError('Product insert did not return an ID')
            await connection.commit()
            return cursor.lastrowid

    async def set_product(
        self,
        product_id: int,
        *,
        name: str | None = None,
        price=None,
        active=None,
        format: str | None = None,
    ):
        # product_type is fixed when the product is created and cannot be changed here.
        if name is not None and (not name.strip() or len(name.strip()) > 80):
            raise ShopError('Tên cần 1–80 ký tự.')
        if price is not None and not 1 <= price <= MAX_TOPUP:
            raise ShopError('Giá phải từ 1 đến 10.000.000.')
        if format is not None:
            try:
                format = normalize_format(format)
            except ProductFormatError as error:
                raise ShopError(str(error)) from error
        async with self.connect() as connection:
            cursor = await connection.execute(
                """
                UPDATE products SET name=COALESCE(?, name), price=COALESCE(?, price),
                    active=COALESCE(?, active), format=COALESCE(?, format)
                    WHERE id=? AND deleted_at IS NULL
            """,
                (
                    name.strip() if name is not None else None,
                    price,
                    active,
                    format,
                    product_id,
                ),
            )
            if not cursor.rowcount:
                raise ShopError('Không tìm thấy sản phẩm.')
            await connection.commit()

    async def delete_product(self, product_id: int):
        # Keep delivered stock and order history available to existing customers.
        async with self.connect() as connection:
            await connection.execute('BEGIN IMMEDIATE')
            cursor = await connection.execute(
                'UPDATE products SET active=0, deleted_at=? WHERE id=? AND deleted_at IS NULL',
                (int(time.time()), product_id),
            )
            if not cursor.rowcount:
                raise ShopError('Không tìm thấy sản phẩm.', 'product_not_found', 404)
            await connection.commit()

    async def add_inventory(
        self,
        product_id: int,
        rows: Iterable[InventoryAccount],
        *,
        expected_format: str | None = None,
        announce_restock: bool | None = False,
    ):
        async with self.connect() as connection:
            await connection.execute('BEGIN IMMEDIATE')
            product = await (
                await connection.execute(
                    'SELECT * FROM products WHERE id=? AND deleted_at IS NULL', (product_id,)
                )
            ).fetchone()
            if product is None:
                raise ShopError('Không tìm thấy sản phẩm.')
            if expected_format is not None and product['format'] != expected_format:
                raise ShopError(
                    'Format đã thay đổi. Vui lòng chọn lại sản phẩm trước khi nhập kho.',
                    'format_changed',
                    409,
                )
            total = 0
            product_type = product['product_type']

            def parameters():
                nonlocal total
                selected = format_fields(product['format'])
                for total, account in enumerate(rows, 1):
                    values = account.values()
                    validate_account_fields(selected, dict(zip(INVENTORY_FIELDS, values)), total)
                    yield (product_id, product_type, *values)

            columns = ', '.join(INVENTORY_FIELDS)
            placeholders = ', '.join('?' for _ in INVENTORY_FIELDS)
            try:
                cursor = await connection.executemany(
                    f"""
                    INSERT INTO inventory(product_id, product_type, {columns}) VALUES(?, ?, {placeholders})
                    ON CONFLICT DO NOTHING
                    """,
                    parameters(),
                )
            except ProductFormatError as error:
                raise ShopError(str(error)) from error
            added = cursor.rowcount
            if added > 0 and (
                announce_restock is True
                or (announce_restock is None and added >= RESTOCK_NOTIFICATION_THRESHOLD)
            ):
                await enqueue_restock(connection, product, added)
            await connection.commit()
            return added, total - added

    async def export_unsold_accounts(
        self,
        product_id: int,
        *,
        quantity: int | None = None,
        remove: bool = False,
    ) -> tuple[aiosqlite.Row, bytes, int]:
        async with self.connect() as connection:
            if remove:
                await connection.execute('BEGIN IMMEDIATE')
            product = await (
                await connection.execute(
                    'SELECT * FROM products WHERE id=? AND deleted_at IS NULL', (product_id,)
                )
            ).fetchone()
            if product is None:
                raise ShopError('Không tìm thấy sản phẩm.', 'product_not_found', 404)
            if quantity is not None:
                rows = await (
                    await connection.execute(
                        'SELECT * FROM inventory WHERE product_id=? AND order_id IS NULL ORDER BY id LIMIT ?',
                        (product_id, quantity),
                    )
                ).fetchall()
            else:
                rows = await (
                    await connection.execute(
                        'SELECT * FROM inventory WHERE product_id=? AND order_id IS NULL ORDER BY id',
                        (product_id,),
                    )
                ).fetchall()
            if not rows:
                raise ShopError('Chưa có tài khoản chưa bán để tải về.', 'empty_stock', 422)
            if quantity is not None and len(rows) < quantity:
                raise ShopError(
                    f'Kho chỉ còn {len(rows)} tài khoản chưa bán.',
                    'insufficient_stock',
                    409,
                )
            try:
                body = render_accounts(product['format'], rows, omit_empty=True)
            except ProductFormatError as error:
                raise ShopError(
                    'Hàng chưa sẵn sàng. Vui lòng liên hệ hỗ trợ.', 'invalid_inventory', 409
                ) from error
            if remove:
                ids = [row['id'] for row in rows]
                for start in range(0, len(ids), 500):
                    chunk = ids[start : start + 500]
                    placeholders = ','.join('?' for _ in chunk)
                    await connection.execute(
                        f'DELETE FROM inventory WHERE order_id IS NULL AND id IN ({placeholders})',
                        chunk,
                    )
                await connection.commit()
            return product, body, len(rows)

    async def unsold_accounts(self, product_id: int) -> tuple[aiosqlite.Row, bytes]:
        product, body, _ = await self.export_unsold_accounts(product_id)
        return product, body

    async def clear_unsold_accounts(self, product_id: int) -> int:
        async with self.connect() as connection:
            await connection.execute('BEGIN IMMEDIATE')
            product = await (
                await connection.execute(
                    'SELECT id FROM products WHERE id=? AND deleted_at IS NULL', (product_id,)
                )
            ).fetchone()
            if product is None:
                raise ShopError('Không tìm thấy sản phẩm.', 'product_not_found', 404)
            cursor = await connection.execute(
                'DELETE FROM inventory WHERE product_id=? AND order_id IS NULL', (product_id,)
            )
            if not cursor.rowcount:
                await connection.rollback()
                raise ShopError('Chưa có tài khoản chưa bán để xóa.', 'empty_stock', 422)
            await connection.commit()
            return cursor.rowcount

    async def delete_unsold_by_keys(self, product_id: int, raw_keys: Iterable[str]) -> dict:
        unique_keys: list[str] = []
        seen: set[str] = set()
        for raw in raw_keys:
            cleaned = raw.strip()
            if '|' in cleaned:
                cleaned = cleaned.split('|', 1)[0].strip()
            if not cleaned:
                continue
            folded = cleaned.casefold()
            if folded not in seen:
                seen.add(folded)
                unique_keys.append(cleaned)
        if not unique_keys:
            raise ShopError('Vui lòng nhập ít nhất 1 khóa cần xóa.', 'empty_keys', 422)
        async with self.connect() as connection:
            await connection.execute('BEGIN IMMEDIATE')
            product = await (
                await connection.execute(
                    'SELECT id, format FROM products WHERE id=? AND deleted_at IS NULL',
                    (product_id,),
                )
            ).fetchone()
            if product is None:
                raise ShopError('Không tìm thấy sản phẩm.', 'product_not_found', 404)
            fields = set(format_fields(product['format']))
            has_username = 'username' in fields
            has_email = 'email' in fields
            deleted = 0
            for start in range(0, len(unique_keys), 250):
                chunk = unique_keys[start : start + 250]
                placeholders = ','.join('?' for _ in chunk)
                if has_username and has_email:
                    cursor = await connection.execute(
                        f"""DELETE FROM inventory
                        WHERE product_id=? AND order_id IS NULL
                          AND (username COLLATE NOCASE IN ({placeholders})
                               OR email COLLATE NOCASE IN ({placeholders}))""",
                        (product_id, *chunk, *chunk),
                    )
                elif has_username:
                    cursor = await connection.execute(
                        f"""DELETE FROM inventory
                        WHERE product_id=? AND order_id IS NULL
                          AND username COLLATE NOCASE IN ({placeholders})""",
                        (product_id, *chunk),
                    )
                else:
                    cursor = await connection.execute(
                        f"""DELETE FROM inventory
                        WHERE product_id=? AND order_id IS NULL
                          AND email COLLATE NOCASE IN ({placeholders})""",
                        (product_id, *chunk),
                    )
                deleted += cursor.rowcount
            await connection.commit()
        return {
            'deleted': deleted,
            'requested': len(unique_keys),
            'not_found': max(0, len(unique_keys) - deleted),
        }

    async def get_settings(self) -> dict[str, str]:
        async with self.connect() as connection:
            rows = await (await connection.execute('SELECT key, value FROM settings')).fetchall()
            return {row['key'].removeprefix(DATABASE_CONFIG_PREFIX): row['value'] for row in rows}

    async def set_settings(self, updates: dict[str, str]) -> dict[str, str]:
        stamp = int(time.time())
        async with self.connect() as connection:
            await connection.execute('BEGIN IMMEDIATE')
            for key, value in updates.items():
                await connection.execute(
                    """INSERT INTO settings(key, value, updated_at) VALUES(?,?,?)
                    ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
                    (
                        DATABASE_CONFIG_PREFIX + key.removeprefix(DATABASE_CONFIG_PREFIX),
                        str(value),
                        stamp,
                    ),
                )
            await connection.commit()
        return await self.get_settings()

    async def payment_settings(self, configuration: Config) -> dict:
        return resolve_payment_settings(await self.get_settings(), configuration)

    async def inventory_import_max_mb(self) -> int:
        stored = await self.get_settings()
        try:
            limit = int(stored.get(INVENTORY_IMPORT_MAX_MB_KEY, ''))
        except ValueError:
            return DEFAULT_INVENTORY_IMPORT_MAX_MB
        return limit if limit > 0 else DEFAULT_INVENTORY_IMPORT_MAX_MB

    async def set_bank_settings(self, updates: dict, current: dict):
        """Preserve issued receiving details before replacing the active bank settings."""
        stamp = int(time.time())
        async with self.connect() as connection:
            await connection.execute('BEGIN IMMEDIATE')
            await connection.execute(
                """UPDATE topups SET
                bank_account=CASE WHEN COALESCE(bank_account,'')='' THEN ? ELSE bank_account END,
                bank_gateway=CASE WHEN COALESCE(bank_gateway,'')='' THEN ? ELSE bank_gateway END
                WHERE method='bank' AND status IN ('pending','expired')""",
                (current['bank_account'], current['pay2s_gateway'] or current['bank_name']),
            )
            for key, value in updates.items():
                await connection.execute(
                    """INSERT INTO settings(key,value,updated_at) VALUES(?,?,?)
                    ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
                    (
                        DATABASE_CONFIG_PREFIX + key.removeprefix(DATABASE_CONFIG_PREFIX),
                        str(value),
                        stamp,
                    ),
                )
            await connection.commit()

    async def bank_config(self, configuration):
        """Resolve persisted receiving details while keeping secrets in environment config."""
        settings = await self.payment_settings(configuration)
        return replace(
            configuration,
            **{
                key: settings[key]
                for key in (
                    'bank_name',
                    'bank_account',
                    'bank_owner',
                    'pay2s_gateway',
                )
            },
        )

    async def create_topup(
        self,
        user_id: int,
        amount: int,
        method: str = 'bank',
        exchange_rate: int | None = None,
        wallet: str = '',
        bank_account: str = '',
        bank_gateway: str = '',
    ):
        if not MIN_TOPUP <= amount <= MAX_TOPUP:
            raise ShopError('Số tiền nạp phải từ 10.000 đến 10.000.000.')
        if method not in ('bank', 'usdt_bep20'):
            raise ShopError('Phương thức nạp tiền không hợp lệ.')
        async with self.connect() as connection:
            await connection.execute('BEGIN IMMEDIATE')
            stamp = int(time.time())
            await self.expire_topups(connection, stamp)
            existing = await (
                await connection.execute(
                    """
                SELECT * FROM topups
                WHERE user_id=? AND amount=? AND method=? AND status='pending'
                  AND ((method='bank' AND COALESCE(bank_account,'')=? AND COALESCE(bank_gateway,'')=?)
                       OR (method='usdt_bep20' AND usdt_wallet=?))
                ORDER BY id DESC LIMIT 1
            """,
                    (
                        user_id,
                        amount,
                        method,
                        bank_account,
                        bank_gateway.upper(),
                        wallet.strip().lower(),
                    ),
                )
            ).fetchone()
            if existing:
                await connection.commit()
                return existing
            pending = await (
                await connection.execute(
                    "SELECT COUNT(*) FROM topups WHERE user_id=? AND status='pending'", (user_id,)
                )
            ).fetchone()
            if pending is None:
                raise RuntimeError('Topup count query did not return a row')
            if pending[0] >= 5:
                raise ShopError('Bạn có 5 yêu cầu đang chờ. Vui lòng liên hệ hỗ trợ xử lý trước.')

            usdt_amount: str | None = None
            rate_value: int | None = None
            if method == 'usdt_bep20':
                if exchange_rate is None:
                    row_rate = await (
                        await connection.execute(
                            'SELECT value FROM settings WHERE key=?',
                            (DATABASE_CONFIG_PREFIX + 'usdt_vnd_rate',),
                        )
                    ).fetchone()
                    try:
                        rate_value = int(row_rate['value']) if row_rate else 26000
                    except (ValueError, TypeError):
                        rate_value = 26000
                else:
                    rate_value = exchange_rate
                if not isinstance(rate_value, int) or not 1000 <= rate_value <= 1_000_000:
                    raise ShopError('Tỷ giá USDT phải từ 1000 đến 1000000.')
                if not valid_bep20_address(wallet):
                    raise ShopError('Địa chỉ ví BEP-20 không hợp lệ.')
                # Round upward using integers: never undercharge through float rounding.
                base_units = max(1, (amount * USDT_AMOUNT_SCALE + rate_value - 1) // rate_value)
                occupied = {
                    parse_usdt_units(row['usdt_amount'])
                    for row in await (
                        await connection.execute(
                            """SELECT usdt_amount FROM topups WHERE method='usdt_bep20'
                            AND (status='pending' OR expires_at>=?) AND usdt_amount IS NOT NULL""",
                            (stamp - USDT_TOPUP_GRACE_SECONDS,),
                        )
                    ).fetchall()
                }
                for candidate in range(base_units, base_units + USDT_AMOUNT_SLOTS):
                    if candidate not in occupied:
                        usdt_amount = format_usdt_units(candidate)
                        break
                if usdt_amount is None:
                    raise ShopError(
                        'Hệ thống đang có nhiều yêu cầu cùng mệnh giá USDT. Vui lòng thử số tiền khác.'
                    )

            reference = await self._available_topup_reference(connection)
            cursor = await connection.execute(
                """INSERT INTO topups(user_id, amount, created_at, expires_at, reference,
                method, usdt_amount, exchange_rate, usdt_wallet, bank_account, bank_gateway)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    user_id,
                    amount,
                    stamp,
                    stamp + TOPUP_TTL_SECONDS,
                    reference,
                    method,
                    usdt_amount,
                    rate_value,
                    wallet.strip().lower() if method == 'usdt_bep20' else None,
                    bank_account if method == 'bank' else None,
                    bank_gateway.upper() if method == 'bank' else None,
                ),
            )
            row = await (
                await connection.execute('SELECT * FROM topups WHERE id=?', (cursor.lastrowid,))
            ).fetchone()
            if row is None:
                raise RuntimeError('Created topup could not be read')
            await connection.commit()
            return row

    async def has_active_usdt_topups(self, grace_seconds: int = USDT_TOPUP_GRACE_SECONDS) -> bool:
        async with self.connect() as connection:
            stamp = int(time.time())
            if await self.expire_topups(connection, stamp):
                await connection.commit()
            row = await (
                await connection.execute(
                    """SELECT 1 FROM topups
                    WHERE method='usdt_bep20'
                      AND (status='pending' OR (status='expired' AND expires_at>=?))
                    LIMIT 1""",
                    (stamp - grace_seconds,),
                )
            ).fetchone()
            return row is not None

    async def apply_usdt_transfers(
        self,
        transfers: list[UsdtTransfer],
        wallet: str,
        fallback_rate: int = 26000,
    ) -> list[dict]:
        return await apply_usdt_transfers(self, transfers, wallet, fallback_rate)

    async def process_topup(self, topup_id: int, admin_id: int, approve: bool):
        async with self.connect() as connection:
            await connection.execute('BEGIN IMMEDIATE')
            stamp = int(time.time())
            await self.expire_topups(connection, stamp)
            row = await (
                await connection.execute('SELECT * FROM topups WHERE id=?', (topup_id,))
            ).fetchone()
            if row and row['status'] == 'expired':
                await connection.commit()
                raise ShopError(
                    'Yêu cầu nạp đã hết hạn. Vui lòng đối soát giao dịch với hỗ trợ.',
                    'topup_expired',
                )
            if not row or row['status'] != 'pending':
                raise ShopError('Yêu cầu không tồn tại hoặc đã được xử lý.')
            await connection.execute(
                'UPDATE topups SET status=?, processed_at=?, processed_by=? WHERE id=?',
                ('approved' if approve else 'rejected', stamp, admin_id, topup_id),
            )
            if approve:
                await connection.execute(
                    """
                    UPDATE users SET balance=balance+?, total_topup=total_topup+? WHERE user_id=?
                """,
                    (row['amount'], row['amount'], row['user_id']),
                )
            await connection.commit()
            return row

    async def topups(self, user_id=None, pending_only=False, offset=0, limit=10):
        async with self.connect() as connection:
            if await self.expire_topups(connection, int(time.time())):
                await connection.commit()
            return list(
                await (
                    await connection.execute(
                        """
                SELECT * FROM topups WHERE (? IS NULL OR user_id=?) AND (?=0 OR status='pending')
                ORDER BY id DESC LIMIT ? OFFSET ?
            """,
                        (user_id, user_id, int(pending_only), limit, offset),
                    )
                ).fetchall()
            )

    async def apply_pay2s_transactions(
        self, transactions: list[Pay2STransaction], bank_account: str, gateway: str
    ):
        """Commit receipts, matching and wallet credits together before ACK."""
        credited = []
        async with self.connect() as connection:
            await connection.execute('BEGIN IMMEDIATE')
            for transaction in transactions:
                stamp = int(time.time())
                await self.expire_topups(connection, stamp)
                reference, reference_error = transaction.topup_reference()
                matched_topup = (
                    (
                        await (
                            await connection.execute(
                                'SELECT * FROM topups WHERE reference=? COLLATE NOCASE',
                                (reference,),
                            )
                        ).fetchone()
                    )
                    if reference is not None
                    else None
                )
                topup_id = matched_topup['id'] if matched_topup is not None else None
                checksum = transaction.checksum or None
                existing = list(
                    await (
                        await connection.execute(
                            """
                    SELECT * FROM pay2s_transactions WHERE external_id=?
                    OR (checksum IS NOT NULL AND checksum=?)
                    OR (gateway=? AND account_number=? AND transaction_number=?)
                """,
                            (
                                transaction.id,
                                checksum,
                                transaction.gateway,
                                transaction.accountNumber,
                                transaction.transactionNumber,
                            ),
                        )
                    ).fetchall()
                )
                if existing:
                    # Retries may add optional metadata or a second provider ID.
                    # The money, destination, direction and reference must agree.
                    if len(existing) != 1 or any(
                        (
                            row['gateway'],
                            row['account_number'],
                            row['transfer_type'],
                            row['amount'],
                            row['reference'],
                        )
                        != (
                            transaction.gateway,
                            transaction.accountNumber,
                            transaction.transferType,
                            transaction.transferAmount,
                            reference,
                        )
                        for row in existing
                    ):
                        raise ShopError(
                            'Giao dịch Pay2S trùng mã nhưng khác nội dung.',
                            'pay2s_transaction_conflict',
                            409,
                        )
                    continue

                status, reason = 'ignored', ''
                topup = None
                if transaction.transferType != 'IN':
                    reason = 'not_incoming'
                elif transaction.accountNumber != (
                    matched_topup['bank_account']
                    if matched_topup and matched_topup['bank_account']
                    else bank_account
                ) or transaction.gateway != (
                    matched_topup['bank_gateway']
                    if matched_topup and matched_topup['bank_gateway']
                    else gateway.upper()
                ):
                    reason = 'wrong_destination'
                elif reference_error:
                    status = 'ignored' if reference_error == 'missing_reference' else 'review'
                    reason = reference_error
                else:
                    topup = matched_topup
                    if topup is None:
                        status, reason = 'review', 'topup_not_found'
                    elif topup['amount'] != transaction.transferAmount:
                        status, reason = 'review', 'amount_mismatch'
                    elif topup['status'] == 'approved':
                        status, reason = 'already_approved', 'already_approved'
                    elif topup['status'] == 'rejected':
                        status, reason = 'review', 'topup_rejected'
                    elif topup['status'] == 'expired':
                        status, reason = 'review', 'topup_expired'
                    else:
                        status, reason = 'credited', 'matched'

                await connection.execute(
                    """
                    INSERT INTO pay2s_transactions(external_id, gateway, account_number, transaction_number,
                        checksum, transfer_type, amount, content, payment_code, topup_id, reference, status, reason, received_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                    (
                        transaction.id,
                        transaction.gateway,
                        transaction.accountNumber,
                        transaction.transactionNumber,
                        checksum,
                        transaction.transferType,
                        transaction.transferAmount,
                        transaction.content,
                        transaction.paymentCode,
                        topup_id,
                        reference,
                        status,
                        reason,
                        stamp,
                    ),
                )
                if status == 'credited' and topup is not None:
                    await connection.execute(
                        "UPDATE topups SET status='approved', processed_at=?, processed_by=NULL WHERE id=?",
                        (stamp, topup['id']),
                    )
                    await connection.execute(
                        'UPDATE users SET balance=balance+?, total_topup=total_topup+? WHERE user_id=?',
                        (topup['amount'], topup['amount'], topup['user_id']),
                    )
                    credited.append(
                        {
                            'topup_id': topup['id'],
                            'reference': topup['reference'],
                            'user_id': topup['user_id'],
                            'amount': topup['amount'],
                        }
                    )
            await connection.commit()
        return credited

    async def payment_issues(self, offset=0, limit=20, resolved=False):
        async with self.connect() as connection:
            return list(
                await (
                    await connection.execute(
                        f"""
                SELECT p.id, p.external_id, p.amount, p.topup_id, p.reference,
                    COALESCE(r.original_reason, p.reason) AS reason, p.received_at,
                    p.content, p.gateway, p.account_number, p.transaction_number,
                    r.action AS resolution, r.note, r.admin_id, r.resolved_at,
                    t.reference AS resolved_reference, t.user_id AS resolved_user_id
                FROM pay2s_transactions p
                LEFT JOIN payment_issue_resolutions r ON r.transaction_id=p.id
                LEFT JOIN topups t ON t.id=r.topup_id
                WHERE {'r.transaction_id IS NOT NULL' if resolved else 'r.transaction_id IS NULL AND p.id IN (SELECT id FROM pay2s_transactions WHERE ' + OPEN_ISSUE + ')'}
                ORDER BY {'r.resolved_at DESC,' if resolved else ''} p.id DESC LIMIT ? OFFSET ?
            """,
                        (limit, offset),
                    )
                ).fetchall()
            )

    async def create_quote(self, user_id: int, product_id: int, quantity: int):
        if quantity < 1:
            raise ShopError('Số lượng tối thiểu là 1.')
        if quantity > BOT_MAX_QUANTITY:
            raise ShopError('Mỗi lượt mua qua bot tối đa 20.000 tài khoản.', 'quantity_limit', 422)
        product = await self.product(product_id)
        if not product or not product['active']:
            raise ShopError('Sản phẩm không còn được bán.')
        if product['stock'] < quantity:
            raise ShopError(f'Chỉ còn {product["stock"]} tài khoản. Vui lòng chọn số lượng ít hơn.')
        token = secrets.token_hex(12)
        async with self.connect() as connection:
            await connection.execute(
                'INSERT INTO quotes VALUES(?,?,?,?,?,?)',
                (
                    token,
                    user_id,
                    product_id,
                    quantity,
                    product['price'],
                    int(time.time()) + QUOTE_TTL_SECONDS,
                ),
            )
            await connection.commit()
        return {
            'token': token,
            'name': product['name'],
            'quantity': quantity,
            'amount': product['price'] * quantity,
        }

    async def checkout(self, user_id: int, token: str):
        """Serialize stock + debit. Replaying confirmation returns the original order."""
        async with self.connect() as connection:
            await connection.execute('BEGIN IMMEDIATE')
            order = await self._checkout(connection, user_id, token)
            await connection.commit()
            return order

    async def _checkout(self, connection: aiosqlite.Connection, user_id: int, token: str):
        quote = await (
            await connection.execute(
                'SELECT * FROM quotes WHERE token=? AND user_id=?', (token, user_id)
            )
        ).fetchone()
        if not quote:
            raise ShopError('Vui lòng chọn lại sản phẩm để mua.')
        existing = await (
            await connection.execute('SELECT * FROM orders WHERE quote_token=?', (token,))
        ).fetchone()
        if existing:
            return existing
        if not 1 <= quote['quantity'] <= BOT_MAX_QUANTITY:
            raise ShopError('Mỗi lượt mua qua bot tối đa 20.000 tài khoản.', 'quantity_limit', 422)
        if quote['expires_at'] <= int(time.time()):
            raise ShopError('Đã hết thời gian xác nhận. Vui lòng chọn lại sản phẩm.')
        product = await (
            await connection.execute(
                'SELECT * FROM products WHERE id=? AND deleted_at IS NULL', (quote['product_id'],)
            )
        ).fetchone()
        if product is None or not product['active'] or product['price'] != quote['unit_price']:
            raise ShopError('Sản phẩm đã thay đổi. Vui lòng chọn lại để xem giá mới.')
        item_ids = await self._inventory_for_order(connection, product, quote['quantity'])
        amount = product['price'] * quote['quantity']
        user = await (
            await connection.execute('SELECT * FROM users WHERE user_id=?', (user_id,))
        ).fetchone()
        if user is None:
            raise ShopError('Chưa có tài khoản ví. Vui lòng dùng /start rồi thử lại.')
        if user['balance'] < amount:
            raise ShopError(
                'Số dư không đủ. Vui lòng dùng /topup để nạp tiền.', 'insufficient_balance', 402
            )
        order = await self._insert_order(connection, user_id, token, product, item_ids, amount)
        await connection.execute(
            'UPDATE users SET balance=balance-?, total_spent=total_spent+? WHERE user_id=?',
            (amount, amount, user_id),
        )
        return order

    async def _inventory_for_order(self, connection, product, quantity):
        cursor = await connection.execute(
            """
            SELECT * FROM inventory WHERE product_id=? AND order_id IS NULL ORDER BY id LIMIT ?
        """,
            (product['id'], quantity),
        )
        item_ids = []
        raw_size = 0
        try:
            while batch := await cursor.fetchmany(ORDER_BATCH_SIZE):
                selected = validate_accounts(product['format'], batch)
                for item in batch:
                    raw_size += sum(
                        len((item[field] or '').encode('utf-8')) for field in selected
                    ) + len(selected)
                    if raw_size > self.max_order_bytes:
                        raise ShopError(
                            'Đơn hàng quá lớn để giao trong một file. Vui lòng giảm số lượng.',
                            'delivery_too_large',
                            422,
                        )
                    item_ids.append(item['id'])
        except ProductFormatError as error:
            raise ShopError(
                'Hàng chưa sẵn sàng. Vui lòng liên hệ hỗ trợ.', 'invalid_inventory', 409
            ) from error
        finally:
            await cursor.close()
        if len(item_ids) < quantity:
            raise ShopError('Không đủ hàng. Vui lòng chọn số lượng ít hơn.', 'out_of_stock', 409)
        return item_ids

    async def _insert_order(self, connection, user_id, token, product, item_ids, amount):
        quantity = len(item_ids)
        created_at = int(time.time())
        public_order_id = await self._available_order_id(connection, created_at)
        cursor = await connection.execute(
            """
            INSERT INTO orders(order_id, quote_token, user_id, product_id, product_name, quantity, amount, created_at, format)
            VALUES(?,?,?,?,?,?,?,?,?)
        """,
            (
                public_order_id,
                token,
                user_id,
                product['id'],
                product['name'],
                quantity,
                amount,
                created_at,
                product['format'],
            ),
        )
        order_primary_key = cursor.lastrowid
        await connection.executemany(
            'UPDATE inventory SET order_id=? WHERE id=?',
            [(order_primary_key, item_id) for item_id in item_ids],
        )
        order = await (
            await connection.execute('SELECT * FROM orders WHERE id=?', (order_primary_key,))
        ).fetchone()
        if order is None:
            raise RuntimeError('Created order could not be read')
        return order

    async def create_warranty_order(
        self, original_code: str, quantity: int, request_id: str, admin_id: int
    ):
        async with self.connect() as connection:
            await connection.execute('BEGIN IMMEDIATE')
            original = await (
                await connection.execute(
                    """SELECT o.* FROM orders o
                LEFT JOIN order_warranties w ON w.replacement_id=o.id
                WHERE o.order_id=? AND w.replacement_id IS NULL""",
                    (original_code,),
                )
            ).fetchone()
            if original is None:
                raise ShopError('Không tìm thấy đơn mua gốc.', 'order_not_found', 404)
            existing = await (
                await connection.execute(
                    """SELECT w.original_id, w.admin_id, o.order_id, o.quantity
                FROM order_warranties w JOIN orders o ON o.id=w.replacement_id
                WHERE w.request_id=?""",
                    (request_id,),
                )
            ).fetchone()
            if existing:
                if (existing['original_id'], existing['admin_id'], existing['quantity']) != (
                    original['id'],
                    admin_id,
                    quantity,
                ):
                    raise ShopError(
                        'Mã yêu cầu đã được dùng cho lần bảo hành khác.', 'warranty_conflict', 409
                    )
                return existing['order_id']
            used = await (
                await connection.execute(
                    """SELECT COALESCE(SUM(o.quantity), 0) FROM order_warranties w
                JOIN orders o ON o.id=w.replacement_id WHERE w.original_id=?""",
                    (original['id'],),
                )
            ).fetchone()
            if not 1 <= quantity <= min(BOT_MAX_QUANTITY, original['quantity'] - used[0]):
                raise ShopError(
                    'Số lượng vượt quá số tài khoản còn có thể bảo hành của đơn.',
                    'warranty_quantity',
                    409,
                )
            stock = await (
                await connection.execute(
                    'SELECT COUNT(*) FROM inventory WHERE product_id=? AND order_id IS NULL',
                    (original['product_id'],),
                )
            ).fetchone()
            if stock[0] <= quantity:
                raise ShopError(
                    'Tồn kho phải lớn hơn số tài khoản cần bảo hành.', 'out_of_stock', 409
                )
            product = {
                'id': original['product_id'],
                'name': original['product_name'],
                'format': original['format'],
            }
            item_ids = await self._inventory_for_order(connection, product, quantity)
            token = secrets.token_hex(12)
            await connection.execute(
                'INSERT INTO quotes(token,user_id,product_id,quantity,unit_price,expires_at) VALUES(?,?,?,?,?,?)',
                (token, original['user_id'], product['id'], quantity, 0, 0),
            )
            order = await self._insert_order(
                connection, original['user_id'], token, product, item_ids, 0
            )
            await connection.execute(
                'INSERT INTO order_warranties(replacement_id,original_id,admin_id,request_id) VALUES(?,?,?,?)',
                (order['id'], original['id'], admin_id, request_id),
            )
            await connection.commit()
            return order['order_id']

    @asynccontextmanager
    async def warranty_delivery(self, code: str):
        async with self.connect() as connection:
            await connection.execute('BEGIN IMMEDIATE')
            row = await (
                await connection.execute(
                    """SELECT o.id, o.user_id, o.delivered_at, w.sending_until
                FROM order_warranties w JOIN orders o ON o.id=w.replacement_id WHERE o.order_id=?""",
                    (code,),
                )
            ).fetchone()
            if row is None:
                raise ShopError('Không tìm thấy đơn bảo hành.', 'order_not_found', 404)
            if row['delivered_at'] is None:
                now = int(time.time())
                if row['sending_until'] > now:
                    raise ShopError('Đơn bảo hành đang được gửi.', 'order_in_progress', 409)
                await connection.execute(
                    'UPDATE order_warranties SET sending_until=? WHERE replacement_id=?',
                    (now + 300, row['id']),
                )
            await connection.commit()
        try:
            yield row
        finally:
            if row['delivered_at'] is None:
                async with self.connect() as connection:
                    await connection.execute(
                        'UPDATE order_warranties SET sending_until=0 WHERE replacement_id=? AND sending_until=?',
                        (row['id'], now + 300),
                    )
                    await connection.commit()

    async def get_or_create_api_key(self, user_id: int) -> str:
        if self._key_vault is None:
            raise RuntimeError('Database.initialize() must run before creating API keys')
        async with self.connect() as connection:
            await connection.execute('BEGIN IMMEDIATE')
            row = await (
                await connection.execute('SELECT * FROM api_keys WHERE user_id=?', (user_id,))
            ).fetchone()
            if row is not None and row['key_ciphertext'] is not None:
                return self._read_api_key(row)
            # A legacy hash-only key cannot be reconstructed. Upgrade it once
            # when its owner next starts the bot or opens their API screen.
            key = 'sk_' + secrets.token_urlsafe(32)
            await connection.execute(
                """
                INSERT INTO api_keys(user_id, key_hash, key_ciphertext, created_at) VALUES(?,?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET key_hash=excluded.key_hash,
                    key_ciphertext=excluded.key_ciphertext, created_at=excluded.created_at
            """,
                (user_id, hash_api_key(key), self._key_vault.encrypt(key), int(time.time())),
            )
            await connection.commit()
        return key

    async def api_user(self, key_hash: str):
        async with self.connect() as connection:
            row = await (
                await connection.execute(
                    """
                SELECT u.* FROM users u JOIN api_keys k ON k.user_id=u.user_id WHERE k.key_hash=?
            """,
                    (key_hash,),
                )
            ).fetchone()
            if row is None:
                raise ShopError('API key không hợp lệ.', 'invalid_api_key', 401)
            return row

    async def create_admin_session(
        self,
        session_hash: str,
        user_id: int,
        key_hash: str,
        expires_at: int,
        previous_hash: str | None = None,
    ):
        async with self.connect() as connection:
            await connection.execute(
                'DELETE FROM admin_web_sessions WHERE expires_at<=? OR session_hash=?',
                (int(time.time()), previous_hash),
            )
            await connection.execute(
                'INSERT INTO admin_web_sessions VALUES(?,?,?,?)',
                (session_hash, user_id, key_hash, expires_at),
            )
            await connection.commit()

    async def admin_session_user(self, session_hash: str):
        async with self.connect() as connection:
            row = await (
                await connection.execute(
                    """SELECT s.user_id FROM admin_web_sessions s
                JOIN api_keys k ON k.user_id=s.user_id AND k.key_hash=s.key_hash
                WHERE s.session_hash=? AND s.expires_at>?""",
                    (session_hash, int(time.time())),
                )
            ).fetchone()
            if row is None:
                raise ShopError(
                    'Phiên quản trị đã hết hạn. Vui lòng đăng nhập lại.', 'invalid_session', 401
                )
            return row['user_id']

    async def delete_admin_session(self, session_hash: str):
        async with self.connect() as connection:
            await connection.execute(
                'DELETE FROM admin_web_sessions WHERE session_hash=?', (session_hash,)
            )
            await connection.commit()

    async def api_checkout(
        self, key_hash: str, product_id: int, quantity: int, max_unit_price: int | None = None
    ):
        if not 1 <= quantity <= API_MAX_QUANTITY or product_id <= 0:
            raise ShopError(
                'Kiểm tra mã sản phẩm và nhập số lượng từ 1 đến 100.', 'invalid_purchase', 422
            )
        async with self.connect() as connection:
            await connection.execute('BEGIN IMMEDIATE')
            # Check ownership inside the same transaction as the debit.
            key = await (
                await connection.execute(
                    'SELECT user_id FROM api_keys WHERE key_hash=?', (key_hash,)
                )
            ).fetchone()
            if key is None:
                raise ShopError('API key không hợp lệ.', 'invalid_api_key', 401)
            user_id = key['user_id']
            product = await (
                await connection.execute(
                    'SELECT * FROM products WHERE id=? AND active=1 AND deleted_at IS NULL',
                    (product_id,),
                )
            ).fetchone()
            if product is None:
                raise ShopError('Sản phẩm không tồn tại hoặc ngừng bán.', 'product_not_found', 404)
            if max_unit_price is not None and product['price'] > max_unit_price:
                raise ShopError(
                    'Giá sản phẩm cao hơn mức bạn đã chọn.', 'price_limit_exceeded', 409
                )
            token = secrets.token_hex(12)
            await connection.execute(
                'INSERT INTO quotes VALUES(?,?,?,?,?,?)',
                (
                    token,
                    user_id,
                    product_id,
                    quantity,
                    product['price'],
                    int(time.time()) + QUOTE_TTL_SECONDS,
                ),
            )
            order = await self._checkout(connection, user_id, token)
            await connection.commit()
            return order

    async def history(self, user_id: int, offset=0, limit=10):
        async with self.connect() as connection:
            return list(
                await (
                    await connection.execute(
                        'SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT ? OFFSET ?',
                        (user_id, limit, offset),
                    )
                ).fetchall()
            )

    async def order_info(self, order_id: int | str, user_id: int):
        numeric_id = isinstance(order_id, int) or (order_id.isascii() and order_id.isdecimal())
        column = 'id' if numeric_id else 'order_id'
        async with self.connect() as connection:
            row = await (
                await connection.execute(
                    f"""SELECT o.*, original.order_id AS original_order_id FROM orders o
                    LEFT JOIN order_warranties w ON w.replacement_id=o.id
                    LEFT JOIN orders original ON original.id=w.original_id
                    WHERE o.{column}=? AND o.user_id=?""",
                    (order_id, user_id),
                )
            ).fetchone()
            if not row:
                raise ShopError('Không tìm thấy đơn hàng của bạn.', 'order_not_found', 404)
            return row

    async def order(self, order_id: int | str, user_id: int, *, include_product_type: bool = False):
        row = await self.order_info(order_id, user_id)
        columns = (*INVENTORY_FIELDS, 'product_type') if include_product_type else INVENTORY_FIELDS
        async with self.connect() as connection:
            items = list(
                await (
                    await connection.execute(
                        f'SELECT {", ".join(columns)} FROM inventory WHERE order_id=? ORDER BY id',
                        (row['id'],),
                    )
                ).fetchall()
            )
            return row, items

    async def mark_delivered(self, order_id: int):
        async with self.connect() as connection:
            await connection.execute(
                'UPDATE orders SET delivered_at=COALESCE(delivered_at, ?) WHERE id=?',
                (int(time.time()), order_id),
            )
            await connection.commit()
