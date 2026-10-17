from __future__ import annotations

import secrets
import time
from collections.abc import Collection, Mapping
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite

from app.api_keys import ApiKeyVault, hash_api_key
from app.constants import (
    API_MAX_QUANTITY,
    BOT_MAX_QUANTITY,
    MAX_TOPUP,
    MIN_TOPUP,
    ORDER_BATCH_SIZE,
    QUOTE_TTL_SECONDS,
    TOPUP_TTL_SECONDS,
)
from app.errors import ShopError
from app.i18n import LANGUAGES
from app.identifiers import make_order_id, make_topup_reference
from app.inventory.formats import (
    DEFAULT_PRODUCT_FORMAT,
    ProductFormatError,
    normalize_format,
    validate_accounts,
)
from app.inventory.models import INVENTORY_FIELDS, InventoryAccount
from app.payments.pay2s import Pay2STransaction
from app.storage.migrations import SchemaMigrations


class Database:
    """Persist accounts, orders and payments with atomic wallet and stock updates."""

    def __init__(
        self,
        path: str,
        admin_ids: Collection[int] | None = None,
        settings: Mapping[str, str] | None = None,
    ):
        self.path = path
        self.admin_ids = frozenset(admin_ids or ())
        self.settings = dict(settings or {})
        self.api_key_path = Path(path).with_suffix('.api-key')
        self._key_vault: ApiKeyVault | None = None
        self.max_order_bytes = 40 * 1024 * 1024

    @asynccontextmanager
    async def connect(self):
        async with aiosqlite.connect(self.path, timeout=30) as conn:
            conn.row_factory = aiosqlite.Row
            await conn.execute('PRAGMA foreign_keys=ON')
            yield conn

    async def init(self):
        await SchemaMigrations(self).apply()
        if self.admin_ids:
            await self._initialize_admin(self.admin_ids)
        await self._save_settings()

    async def _save_settings(self) -> None:
        if not self.settings:
            return
        async with self.connect() as conn:
            await conn.executemany(
                """
                INSERT INTO settings(key, value) VALUES(?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value
                """,
                self.settings.items(),
            )
            await conn.commit()

    async def _initialize_admin(self, admin_ids: Collection[int]) -> None:
        admin_ids = frozenset(admin_ids)
        if len(admin_ids) != 1:
            raise ValueError('Chỉ được cấu hình đúng một ADMIN_IDS để tạo tài khoản admin.')
        admin_id = next(iter(admin_ids))
        async with self.connect() as conn:
            await conn.execute('BEGIN IMMEDIATE')
            await conn.execute(
                "UPDATE users SET role='user' WHERE role='admin' AND user_id<>?", (admin_id,)
            )
            await conn.execute(
                """
                INSERT INTO users(user_id, full_name, role, created_at)
                VALUES(?, 'Administrator', 'admin', ?)
                ON CONFLICT(user_id) DO UPDATE SET role='admin'
                """,
                (admin_id, int(time.time())),
            )
            await conn.commit()
        await self.get_or_create_api_key(admin_id)

    async def acquire_order_slot(self, user_id: int, token: str, limit: int, ttl: int):
        async with self.connect() as conn:
            await conn.execute('BEGIN IMMEDIATE')
            now = int(time.time())
            await conn.execute('DELETE FROM order_processing WHERE expires_at<=?', (now,))
            existing = await (
                await conn.execute('SELECT 1 FROM order_processing WHERE user_id=?', (user_id,))
            ).fetchone()
            if existing:
                raise ShopError(
                    'Bạn đang có đơn hàng được xử lý. Vui lòng đợi hoàn tất.',
                    'order_in_progress',
                    409,
                )
            count = await (await conn.execute('SELECT COUNT(*) FROM order_processing')).fetchone()
            if count[0] >= limit:
                raise ShopError(
                    'Hệ thống đang xử lý đơn hàng khác. Vui lòng thử lại sau.', 'server_busy', 503
                )
            await conn.execute(
                'INSERT INTO order_processing VALUES(?,?,?)', (user_id, token, now + ttl)
            )
            await conn.commit()

    async def release_order_slot(self, token: str):
        async with self.connect() as conn:
            await conn.execute('DELETE FROM order_processing WHERE token=?', (token,))
            await conn.commit()

    async def _expire_topups(self, conn: aiosqlite.Connection, stamp: int):
        await conn.execute(
            "UPDATE topups SET status='expired' WHERE status='pending' AND expires_at<=?", (stamp,)
        )

    async def _available_topup_reference(self, conn: aiosqlite.Connection) -> str:
        for _ in range(100):
            reference = make_topup_reference()
            existing = await (
                await conn.execute(
                    'SELECT 1 FROM topups WHERE reference=? COLLATE NOCASE', (reference,)
                )
            ).fetchone()
            if existing is None:
                return reference
        raise ShopError(
            'Chưa thể tạo mã nạp. Vui lòng thử lại.', 'topup_reference_unavailable', 503
        )

    async def _available_order_id(self, conn: aiosqlite.Connection, created_at: int) -> str:
        for _ in range(100):
            code = make_order_id(created_at)
            existing = await (
                await conn.execute('SELECT 1 FROM orders WHERE order_id=?', (code,))
            ).fetchone()
            if existing is None:
                return code
        raise ShopError('Chưa thể cấp mã đơn. Vui lòng thử lại.', 'order_id_unavailable', 503)

    async def _init_api_keys(self, conn: aiosqlite.Connection):
        columns = {
            row['name']
            for row in await (await conn.execute('PRAGMA table_info(api_keys)')).fetchall()
        }
        if 'key_ciphertext' not in columns:
            await conn.execute('ALTER TABLE api_keys ADD COLUMN key_ciphertext TEXT')
        encrypted = await (
            await conn.execute('SELECT * FROM api_keys WHERE key_ciphertext IS NOT NULL LIMIT 1')
        ).fetchone()
        setting = await (
            await conn.execute(
                "SELECT value FROM settings WHERE key='API_KEY_ENCRYPTION_KEY'"
            )
        ).fetchone()
        if setting is not None:
            self._key_vault = ApiKeyVault.from_key(setting['value'], self.api_key_path)
        else:
            self._key_vault = ApiKeyVault(
                self.api_key_path, require_existing=encrypted is not None
            )
            await conn.execute(
                """
                INSERT INTO settings(key, value) VALUES('API_KEY_ENCRYPTION_KEY', ?)
                ON CONFLICT(key) DO NOTHING
                """,
                (self.api_key_path.read_text(encoding='ascii'),),
            )
        if encrypted is not None:
            self._read_api_key(encrypted)

    def _read_api_key(self, row: aiosqlite.Row) -> str:
        if self._key_vault is None:
            raise RuntimeError('Database.init() must run before reading API keys')
        key = self._key_vault.decrypt(row['key_ciphertext'])
        if not secrets.compare_digest(hash_api_key(key), row['key_hash']):
            raise RuntimeError('Stored API key does not match its authentication hash')
        return key

    async def ensure_user(self, user_id: int, _username: str | None, full_name: str):
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO users(user_id, full_name, role, created_at)
                VALUES(?,?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET full_name=excluded.full_name
            """,
                (user_id, full_name, 'user', int(time.time())),
            )
            await conn.commit()

    async def user(self, user_id: int):
        async with self.connect() as conn:
            return await (
                await conn.execute('SELECT * FROM users WHERE user_id=?', (user_id,))
            ).fetchone()

    async def set_language(self, user_id: int, language: str):
        if language not in LANGUAGES:
            raise ShopError('Ngôn ngữ không hợp lệ.')
        async with self.connect() as conn:
            await conn.execute('UPDATE users SET language=? WHERE user_id=?', (language, user_id))
            await conn.commit()

    async def remember_ui_page(self, user_id: int, message_id: int):
        async with self.connect() as conn:
            await conn.execute(
                'INSERT OR IGNORE INTO telegram_ui_pages(user_id, message_id) VALUES(?,?)',
                (user_id, message_id),
            )
            await conn.commit()

    async def ui_pages(self, user_id: int) -> list[int]:
        async with self.connect() as conn:
            rows = await (
                await conn.execute(
                    'SELECT message_id FROM telegram_ui_pages WHERE user_id=? ORDER BY message_id',
                    (user_id,),
                )
            ).fetchall()
            return [row['message_id'] for row in rows]

    async def forget_ui_pages(self, user_id: int, message_ids: list[int]):
        async with self.connect() as conn:
            await conn.executemany(
                'DELETE FROM telegram_ui_pages WHERE user_id=? AND message_id=?',
                [(user_id, message_id) for message_id in message_ids],
            )
            await conn.commit()

    async def products(self, active_only=True, offset=0, limit=10):
        async with self.connect() as conn:
            return list(
                await (
                    await conn.execute(
                        """
                SELECT p.*, COUNT(i.id) AS stock FROM products p
                LEFT JOIN inventory i ON i.product_id=p.id AND i.order_id IS NULL
                WHERE (?=0 OR p.active=1) GROUP BY p.id ORDER BY p.id LIMIT ? OFFSET ?
            """,
                        (int(active_only), limit, offset),
                    )
                ).fetchall()
            )

    async def product(self, product_id: int):
        async with self.connect() as conn:
            return await (
                await conn.execute(
                    """
                SELECT p.*, COUNT(i.id) AS stock FROM products p
                LEFT JOIN inventory i ON i.product_id=p.id AND i.order_id IS NULL
                WHERE p.id=? GROUP BY p.id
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
        except ProductFormatError as exc:
            raise ShopError(str(exc)) from exc
        async with self.connect() as conn:
            cur = await conn.execute(
                'INSERT INTO products(name, description, price, format, product_type) VALUES(?,?,?,?,?)',
                (name.strip(), description, price, format, product_type.strip()),
            )
            if cur.lastrowid is None:
                raise RuntimeError('Product insert did not return an ID')
            await conn.commit()
            return cur.lastrowid

    async def set_product(
        self,
        product_id: int,
        *,
        name: str | None = None,
        description: str | None = None,
        price=None,
        active=None,
        format: str | None = None,
        product_type: str | None = None,
    ):
        if name is not None and (not name.strip() or len(name) > 80):
            raise ShopError('Tên cần 1–80 ký tự.')
        if description is not None and len(description) > 1000:
            raise ShopError('Mô tả tối đa 1.000 ký tự.')
        if price is not None and not 1 <= price <= MAX_TOPUP:
            raise ShopError('Giá phải từ 1 đến 10.000.000.')
        if active is not None and active not in (0, 1):
            raise ShopError('Trạng thái chỉ nhận 0 hoặc 1.')
        if format is not None:
            try:
                format = normalize_format(format)
            except ProductFormatError as exc:
                raise ShopError(str(exc)) from exc
        if product_type is not None and (
            not product_type.strip() or len(product_type.strip()) > 80
        ):
            raise ShopError('Product type cần từ 1 đến 80 ký tự.')
        async with self.connect() as conn:
            cur = await conn.execute(
                """
                UPDATE products SET name=COALESCE(?, name), description=COALESCE(?, description),
                    price=COALESCE(?, price), active=COALESCE(?, active),
                    format=COALESCE(?, format), product_type=COALESCE(?, product_type) WHERE id=?
            """,
                (
                    name.strip() if name is not None else None,
                    description if description is not None else None,
                    price,
                    active,
                    format,
                    product_type.strip() if product_type is not None else None,
                    product_id,
                ),
            )
            if not cur.rowcount:
                raise ShopError('Không tìm thấy sản phẩm.')
            await conn.commit()

    async def add_inventory(self, product_id: int, rows: list[InventoryAccount]):
        product = await self.product(product_id)
        if product is None:
            raise ShopError('Không tìm thấy sản phẩm.')
        try:
            validate_accounts(
                product['format'],
                [dict(zip(INVENTORY_FIELDS, account.values())) for account in rows],
            )
        except ProductFormatError as exc:
            raise ShopError(str(exc)) from exc
        async with self.connect() as conn:
            added = 0
            columns = ', '.join(INVENTORY_FIELDS)
            placeholders = ', '.join('?' for _ in INVENTORY_FIELDS)
            for account in rows:
                cur = await conn.execute(
                    f"""
                    INSERT INTO inventory(product_id, product_type, {columns}) VALUES(?, ?, {placeholders})
                    ON CONFLICT DO NOTHING
                """,
                    (product_id, product['product_type'], *account.values()),
                )
                added += cur.rowcount
            await conn.commit()
            return added, len(rows) - added

    async def create_topup(self, user_id: int, amount: int):
        if not MIN_TOPUP <= amount <= MAX_TOPUP:
            raise ShopError('Số tiền nạp phải từ 10.000 đến 10.000.000.')
        async with self.connect() as conn:
            await conn.execute('BEGIN IMMEDIATE')
            stamp = int(time.time())
            await self._expire_topups(conn, stamp)
            existing = await (
                await conn.execute(
                    """
                SELECT * FROM topups WHERE user_id=? AND amount=? AND status='pending' ORDER BY id DESC LIMIT 1
            """,
                    (user_id, amount),
                )
            ).fetchone()
            if existing:
                await conn.commit()
                return existing
            pending = await (
                await conn.execute(
                    "SELECT COUNT(*) FROM topups WHERE user_id=? AND status='pending'", (user_id,)
                )
            ).fetchone()
            if pending is None:
                raise RuntimeError('Topup count query did not return a row')
            if pending[0] >= 5:
                raise ShopError('Bạn có 5 yêu cầu đang chờ. Vui lòng liên hệ hỗ trợ xử lý trước.')
            reference = await self._available_topup_reference(conn)
            cur = await conn.execute(
                'INSERT INTO topups(user_id, amount, created_at, expires_at, reference) VALUES(?,?,?,?,?)',
                (user_id, amount, stamp, stamp + TOPUP_TTL_SECONDS, reference),
            )
            row = await (
                await conn.execute('SELECT * FROM topups WHERE id=?', (cur.lastrowid,))
            ).fetchone()
            if row is None:
                raise RuntimeError('Created topup could not be read')
            await conn.commit()
            return row

    async def process_topup(self, topup_id: int, admin_id: int, approve: bool):
        async with self.connect() as conn:
            await conn.execute('BEGIN IMMEDIATE')
            stamp = int(time.time())
            await self._expire_topups(conn, stamp)
            row = await (
                await conn.execute('SELECT * FROM topups WHERE id=?', (topup_id,))
            ).fetchone()
            if row and row['status'] == 'expired':
                await conn.commit()
                raise ShopError(
                    'Yêu cầu nạp đã hết hạn. Vui lòng đối soát giao dịch với hỗ trợ.',
                    'topup_expired',
                )
            if not row or row['status'] != 'pending':
                raise ShopError('Yêu cầu không tồn tại hoặc đã được xử lý.')
            await conn.execute(
                'UPDATE topups SET status=?, processed_at=?, processed_by=? WHERE id=?',
                ('approved' if approve else 'rejected', stamp, admin_id, topup_id),
            )
            if approve:
                await conn.execute(
                    """
                    UPDATE users SET balance=balance+?, total_topup=total_topup+? WHERE user_id=?
                """,
                    (row['amount'], row['amount'], row['user_id']),
                )
            await conn.commit()
            return row

    async def topups(self, user_id=None, pending_only=False, offset=0, limit=10):
        async with self.connect() as conn:
            await self._expire_topups(conn, int(time.time()))
            await conn.commit()
            return list(
                await (
                    await conn.execute(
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
        async with self.connect() as conn:
            await conn.execute('BEGIN IMMEDIATE')
            for tx in transactions:
                stamp = int(time.time())
                await self._expire_topups(conn, stamp)
                reference, reference_error = tx.topup_reference()
                matched_topup = (
                    (
                        await (
                            await conn.execute(
                                'SELECT * FROM topups WHERE reference=? COLLATE NOCASE',
                                (reference,),
                            )
                        ).fetchone()
                    )
                    if reference is not None
                    else None
                )
                topup_id = matched_topup['id'] if matched_topup is not None else None
                checksum = tx.checksum or None
                existing = list(
                    await (
                        await conn.execute(
                            """
                    SELECT * FROM pay2s_transactions WHERE external_id=?
                    OR (checksum IS NOT NULL AND checksum=?)
                    OR (gateway=? AND account_number=? AND transaction_number=?)
                """,
                            (tx.id, checksum, tx.gateway, tx.accountNumber, tx.transactionNumber),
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
                            tx.gateway,
                            tx.accountNumber,
                            tx.transferType,
                            tx.transferAmount,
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
                if tx.transferType != 'IN':
                    reason = 'not_incoming'
                elif tx.accountNumber != bank_account or tx.gateway != gateway.upper():
                    reason = 'wrong_destination'
                elif reference_error:
                    status = 'ignored' if reference_error == 'missing_reference' else 'review'
                    reason = reference_error
                else:
                    topup = matched_topup
                    if topup is None:
                        status, reason = 'review', 'topup_not_found'
                    elif topup['amount'] != tx.transferAmount:
                        status, reason = 'review', 'amount_mismatch'
                    elif topup['status'] == 'approved':
                        status, reason = 'already_approved', 'already_approved'
                    elif topup['status'] == 'rejected':
                        status, reason = 'review', 'topup_rejected'
                    elif topup['status'] == 'expired':
                        status, reason = 'review', 'topup_expired'
                    else:
                        status, reason = 'credited', 'matched'

                await conn.execute(
                    """
                    INSERT INTO pay2s_transactions(external_id, gateway, account_number, transaction_number,
                        checksum, transfer_type, amount, content, payment_code, topup_id, reference, status, reason, received_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                    (
                        tx.id,
                        tx.gateway,
                        tx.accountNumber,
                        tx.transactionNumber,
                        checksum,
                        tx.transferType,
                        tx.transferAmount,
                        tx.content,
                        tx.paymentCode,
                        topup_id,
                        reference,
                        status,
                        reason,
                        stamp,
                    ),
                )
                if status == 'credited' and topup is not None:
                    await conn.execute(
                        "UPDATE topups SET status='approved', processed_at=?, processed_by=NULL WHERE id=?",
                        (stamp, topup['id']),
                    )
                    await conn.execute(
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
            await conn.commit()
        return credited

    async def payment_issues(self, offset=0, limit=20):
        async with self.connect() as conn:
            return list(
                await (
                    await conn.execute(
                        """
                SELECT id, external_id, amount, topup_id, reference, reason, received_at FROM pay2s_transactions
                WHERE status='review' ORDER BY id DESC LIMIT ? OFFSET ?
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
        p = await self.product(product_id)
        if not p or not p['active']:
            raise ShopError('Sản phẩm không còn được bán.')
        if p['stock'] < quantity:
            raise ShopError(f'Chỉ còn {p["stock"]} tài khoản. Vui lòng chọn số lượng ít hơn.')
        token = secrets.token_hex(12)
        async with self.connect() as conn:
            await conn.execute(
                'INSERT INTO quotes VALUES(?,?,?,?,?,?)',
                (
                    token,
                    user_id,
                    product_id,
                    quantity,
                    p['price'],
                    int(time.time()) + QUOTE_TTL_SECONDS,
                ),
            )
            await conn.commit()
        return {
            'token': token,
            'name': p['name'],
            'quantity': quantity,
            'amount': p['price'] * quantity,
        }

    async def checkout(self, user_id: int, token: str):
        """Serialize stock + debit. Replaying confirmation returns the original order."""
        async with self.connect() as conn:
            await conn.execute('BEGIN IMMEDIATE')
            order = await self._checkout(conn, user_id, token)
            await conn.commit()
            return order

    async def _checkout(self, conn: aiosqlite.Connection, user_id: int, token: str):
        quote = await (
            await conn.execute('SELECT * FROM quotes WHERE token=? AND user_id=?', (token, user_id))
        ).fetchone()
        if not quote:
            raise ShopError('Vui lòng chọn lại sản phẩm để mua.')
        existing = await (
            await conn.execute('SELECT * FROM orders WHERE quote_token=?', (token,))
        ).fetchone()
        if existing:
            return existing
        if not 1 <= quote['quantity'] <= BOT_MAX_QUANTITY:
            raise ShopError('Mỗi lượt mua qua bot tối đa 20.000 tài khoản.', 'quantity_limit', 422)
        if quote['expires_at'] <= int(time.time()):
            raise ShopError('Đã hết thời gian xác nhận. Vui lòng chọn lại sản phẩm.')
        p = await (
            await conn.execute('SELECT * FROM products WHERE id=?', (quote['product_id'],))
        ).fetchone()
        if p is None or not p['active'] or p['price'] != quote['unit_price']:
            raise ShopError('Sản phẩm đã thay đổi. Vui lòng chọn lại để xem giá mới.')
        cursor = await conn.execute(
            """
            SELECT * FROM inventory WHERE product_id=? AND order_id IS NULL ORDER BY id LIMIT ?
        """,
            (p['id'], quote['quantity']),
        )
        item_ids = []
        raw_size = 0
        try:
            while batch := await cursor.fetchmany(ORDER_BATCH_SIZE):
                selected = validate_accounts(p['format'], batch)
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
        except ProductFormatError as exc:
            raise ShopError(
                'Hàng chưa sẵn sàng. Vui lòng liên hệ hỗ trợ.', 'invalid_inventory', 409
            ) from exc
        finally:
            await cursor.close()
        if len(item_ids) < quote['quantity']:
            raise ShopError('Không đủ hàng. Vui lòng chọn số lượng ít hơn.', 'out_of_stock', 409)
        amount = p['price'] * quote['quantity']
        user = await (
            await conn.execute('SELECT * FROM users WHERE user_id=?', (user_id,))
        ).fetchone()
        if user is None:
            raise ShopError('Chưa có tài khoản ví. Vui lòng dùng /start rồi thử lại.')
        if user['balance'] < amount:
            raise ShopError(
                'Số dư không đủ. Vui lòng dùng /topup để nạp tiền.', 'insufficient_balance', 402
            )
        created_at = int(time.time())
        public_order_id = await self._available_order_id(conn, created_at)
        cur = await conn.execute(
            """
            INSERT INTO orders(order_id, quote_token, user_id, product_id, product_name, quantity, amount, created_at, format)
            VALUES(?,?,?,?,?,?,?,?,?)
        """,
            (
                public_order_id,
                token,
                user_id,
                p['id'],
                p['name'],
                quote['quantity'],
                amount,
                created_at,
                p['format'],
            ),
        )
        order_pk = cur.lastrowid
        await conn.executemany(
            'UPDATE inventory SET order_id=? WHERE id=?',
            [(order_pk, item_id) for item_id in item_ids],
        )
        await conn.execute(
            'UPDATE users SET balance=balance-?, total_spent=total_spent+? WHERE user_id=?',
            (amount, amount, user_id),
        )
        order = await (
            await conn.execute('SELECT * FROM orders WHERE id=?', (order_pk,))
        ).fetchone()
        if order is None:
            raise RuntimeError('Created order could not be read')
        return order

    async def get_or_create_api_key(self, user_id: int) -> str:
        if self._key_vault is None:
            raise RuntimeError('Database.init() must run before creating API keys')
        async with self.connect() as conn:
            await conn.execute('BEGIN IMMEDIATE')
            row = await (
                await conn.execute('SELECT * FROM api_keys WHERE user_id=?', (user_id,))
            ).fetchone()
            if row is not None and row['key_ciphertext'] is not None:
                return self._read_api_key(row)
            # A legacy hash-only key cannot be reconstructed. Upgrade it once
            # when its owner next starts the bot or opens their API screen.
            key = 'sk_' + secrets.token_urlsafe(32)
            await conn.execute(
                """
                INSERT INTO api_keys(user_id, key_hash, key_ciphertext, created_at) VALUES(?,?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET key_hash=excluded.key_hash,
                    key_ciphertext=excluded.key_ciphertext, created_at=excluded.created_at
            """,
                (user_id, hash_api_key(key), self._key_vault.encrypt(key), int(time.time())),
            )
            await conn.commit()
        return key

    async def api_user(self, key_hash: str):
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    """
                SELECT u.* FROM users u JOIN api_keys k ON k.user_id=u.user_id WHERE k.key_hash=?
            """,
                    (key_hash,),
                )
            ).fetchone()
            if row is None:
                raise ShopError('API key không hợp lệ.', 'invalid_api_key', 401)
            return row

    async def api_checkout(
        self, key_hash: str, product_id: int, quantity: int, max_unit_price: int | None = None
    ):
        if not 1 <= quantity <= API_MAX_QUANTITY or product_id <= 0:
            raise ShopError(
                'Kiểm tra mã sản phẩm và nhập số lượng từ 1 đến 100.', 'invalid_purchase', 422
            )
        async with self.connect() as conn:
            await conn.execute('BEGIN IMMEDIATE')
            # Check ownership inside the same transaction as the debit.
            key = await (
                await conn.execute('SELECT user_id FROM api_keys WHERE key_hash=?', (key_hash,))
            ).fetchone()
            if key is None:
                raise ShopError('API key không hợp lệ.', 'invalid_api_key', 401)
            user_id = key['user_id']
            product = await (
                await conn.execute('SELECT * FROM products WHERE id=? AND active=1', (product_id,))
            ).fetchone()
            if product is None:
                raise ShopError('Sản phẩm không tồn tại hoặc ngừng bán.', 'product_not_found', 404)
            if max_unit_price is not None and product['price'] > max_unit_price:
                raise ShopError(
                    'Giá sản phẩm cao hơn mức bạn đã chọn.', 'price_limit_exceeded', 409
                )
            token = secrets.token_hex(12)
            await conn.execute(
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
            order = await self._checkout(conn, user_id, token)
            await conn.commit()
            return order

    async def history(self, user_id: int, offset=0, limit=10):
        async with self.connect() as conn:
            return list(
                await (
                    await conn.execute(
                        'SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT ? OFFSET ?',
                        (user_id, limit, offset),
                    )
                ).fetchall()
            )

    async def order_info(self, order_id: int | str, user_id: int):
        numeric_id = isinstance(order_id, int) or (order_id.isascii() and order_id.isdecimal())
        column = 'id' if numeric_id else 'order_id'
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    f'SELECT * FROM orders WHERE {column}=? AND user_id=?', (order_id, user_id)
                )
            ).fetchone()
            if not row:
                raise ShopError('Không tìm thấy đơn hàng của bạn.', 'order_not_found', 404)
            return row

    async def order(self, order_id: int | str, user_id: int, *, include_product_type: bool = False):
        row = await self.order_info(order_id, user_id)
        columns = (*INVENTORY_FIELDS, 'product_type') if include_product_type else INVENTORY_FIELDS
        async with self.connect() as conn:
            items = list(
                await (
                    await conn.execute(
                        f'SELECT {", ".join(columns)} FROM inventory WHERE order_id=? ORDER BY id',
                        (row['id'],),
                    )
                ).fetchall()
            )
            return row, items

    async def mark_delivered(self, order_id: int):
        async with self.connect() as conn:
            await conn.execute(
                'UPDATE orders SET delivered_at=COALESCE(delivered_at, ?) WHERE id=?',
                (int(time.time()), order_id),
            )
            await conn.commit()
