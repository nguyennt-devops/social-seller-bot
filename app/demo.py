"""Generate internally consistent fixture data for UI development and tests."""

import json
import random
import secrets
import shutil
import sqlite3
import tempfile
import time
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from app.config import BASE_DIR, Config
from app.constants import LOCAL_TZ, TOPUP_TTL_SECONDS
from app.identifiers import make_order_id
from app.inventory.formats import render_accounts, validate_accounts
from app.inventory.models import INVENTORY_FIELDS, InventoryAccount
from app.storage.database import Database

DEMO_ADMIN_ID = 999_000_001
PROFILE = 'seller-ui-demo-v1'
DEMO_DIR = BASE_DIR / '.runtime' / 'ui-demo'
EMAIL_FORMAT = 'Email|EmailPassword|RefreshToken|ClientId|EmailRecovery|PasswordRecovery'
SOCIAL_FORMAT = 'Username|Password|TwoFA|Email|EmailPassword'

# name, price (VND), stock, active, type, TXT format
CATALOG = [
    ('Hotmail · Graph API', 2500, 1280, 1, 'email-hotmail-graph', EMAIL_FORMAT),
    ('Hotmail · SMTP + Graph', 3500, 420, 1, 'email-hotmail-smtp', EMAIL_FORMAT),
    (
        'Gmail · Có mail khôi phục',
        18000,
        68,
        1,
        'email-gmail',
        'Email|EmailPassword|EmailRecovery|PasswordRecovery',
    ),
    ('Outlook · Đăng ký mới', 2200, 32, 1, 'email-outlook', 'Email|EmailPassword'),
    ('Facebook · Có 2FA', 45000, 8, 1, 'social-facebook', SOCIAL_FORMAT),
    ('Facebook · Business [hết hàng]', 120000, 0, 1, 'social-facebook-business', SOCIAL_FORMAT),
    ('Gmail · Lô hàng cũ [đang ẩn]', 15000, 0, 0, 'email-gmail', 'Email|EmailPassword'),
    ('Instagram · Tài khoản mới', 22000, 200, 1, 'social-instagram', 'Username|Password|TwoFA'),
    ('TikTok · Có email', 12000, 1500, 1, 'social-tiktok', 'Username|Password|Email'),
    ('Outlook · Gói doanh nghiệp', 8500, 73, 1, 'email-outlook-business', EMAIL_FORMAT),
    ('Facebook · Đã xác thực email', 32000, 24, 1, 'social-facebook', SOCIAL_FORMAT),
    ('Hotmail · Gói cơ bản', 1200, 640, 1, 'email-hotmail', 'Email|EmailPassword'),
    ('Instagram · Kho dự phòng [ẩn]', 26000, 120, 0, 'social-instagram', 'Username|Password|TwoFA'),
    ('TikTok · Chờ nhập thêm hàng', 15000, 0, 1, 'social-tiktok', 'Username|Password|Email'),
    ('Outlook · Có mail dự phòng', 5500, 48, 1, 'email-outlook', EMAIL_FORMAT),
    ('Hotmail · Kho số lượng lớn', 900, 10000, 1, 'email-hotmail', 'Email|EmailPassword'),
    ('Mẫu giá tối thiểu · 1 đồng', 1, 1, 1, 'demo-boundary', 'Username|Password'),
    ('Mẫu giá tối đa · 10 triệu đồng', 10000000, 4, 1, 'demo-boundary', 'Username|Password'),
    (
        'Tài nguyên thử nghiệm — tên dài để kiểm tra xuống dòng và căn chỉnh bảng',
        99000,
        320,
        1,
        'demo-long-name',
        SOCIAL_FORMAT,
    ),
    ('Sản phẩm tạm ngừng bán', 75000, 0, 0, 'demo-inactive', 'Username|Password'),
    ('Kiểm tra ký tự <demo> & "dấu ngoặc"', 19000, 12, 1, 'demo-escaping', 'Username|Password'),
    ('Mẫu loại sản phẩm dài', 29000, 37, 1, ('email-' + 'demo-long-type-' * 5)[:80], EMAIL_FORMAT),
    ('Hotmail · Đủ sáu trường', 4500, 260, 1, 'email-hotmail', EMAIL_FORMAT),
    (
        'Tài khoản · Đủ chín trường',
        65000,
        85,
        1,
        'demo-full-format',
        'Username|Password|TwoFA|Email|EmailPassword|RefreshToken|ClientId|EmailRecovery|PasswordRecovery',
    ),
]


def demo_account(product_id: int, serial: int, product_type: str) -> InventoryAccount:
    return InventoryAccount(
        username='' if 'email' in product_type else f'demo_u_{product_id}_{serial:06d}',
        password=f'DEMO_ONLY_pw_{serial:06d}',
        two_fa=f'{serial % 1000000:06d}',
        email=f'demo-{product_id}-{serial:06d}@example.com',
        email_password=f'DEMO_ONLY_mail_pw_{serial:06d}',
        refresh_token=f'demo_refresh_not_a_real_token_{product_id}_{serial:06d}',
        client_id='00000000-0000-4000-8000-000000000000',
        email_recovery=f'recovery-{product_id}-{serial:06d}@example.org',
        recovery_password=None if serial % 3 == 0 else 'DEMO_ONLY_recovery_pw',
    )


def assert_owned_database(path: Path):
    if not path.exists():
        return
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as connection:
        try:
            marker = connection.execute(
                "SELECT value FROM demo_metadata WHERE key='profile'"
            ).fetchone()
        except sqlite3.DatabaseError as error:
            raise ValueError('Từ chối ghi vào database không thuộc bộ UI demo.') from error
        if not marker or marker[0] != PROFILE:
            raise ValueError('Database này không thuộc bộ UI demo.')


async def seed_demo(directory: Path = DEMO_DIR, now: int | None = None) -> dict:
    directory = directory.resolve()
    if (directory / 'shop.db').exists():
        return await _populate_demo(directory, now)
    if directory.exists() and any(directory.iterdir()):
        raise ValueError('Thư mục demo mới cần trống để tránh ghi đè dữ liệu khác.')
    directory.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.ui-demo-build-', dir=directory.parent) as staging:
        await _populate_demo(Path(staging), now)
        shutil.copytree(staging, directory, dirs_exist_ok=True)
    database = Database(str(directory / 'shop.db'))
    await database.initialize()
    return await summarize(database, directory)


async def _populate_demo(directory: Path, now: int | None = None) -> dict:
    directory = directory.resolve()
    path = directory / 'shop.db'
    assert_owned_database(path)
    directory.mkdir(parents=True, exist_ok=True)
    database = Database(str(path))
    await database.initialize()
    now = int(time.time()) if now is None else now
    async with database.connect() as connection:
        exists = await (
            await connection.execute("SELECT 1 FROM sqlite_master WHERE name='demo_metadata'")
        ).fetchone()
    if exists:
        # Keep unprocessed examples visible when reopening a previously generated demo.
        async with database.connect() as connection:
            await connection.execute(
                "UPDATE topups SET created_at=?, expires_at=? WHERE status='pending'",
                (now - 180, now - 180 + TOPUP_TTL_SECONDS),
            )
            await connection.execute(
                "UPDATE pay2s_transactions SET received_at=? WHERE status='review'", (now - 10,)
            )
            await connection.commit()
        key = await database.get_or_create_api_key(DEMO_ADMIN_ID)
        (directory / 'access-key.txt').write_text(key + '\n', encoding='utf-8')
        return await summarize(database, directory)

    random_generator = random.Random(20261114)
    customers = [900_000_001 + index for index in range(120)]
    names = [
        'Nguyễn Minh Anh',
        'Trần Quốc Bảo',
        'Lê Hoài Phương',
        'Phạm Tuấn Kiệt',
        'Hoàng Ngọc Mai',
        'Đỗ Gia Huy',
    ]
    products = []
    for name, price, stock, active, kind, product_format in CATALOG:
        product_id = await database.add_product(
            name,
            'DỮ LIỆU GIẢ để kiểm tra UI. Không phải tài khoản thật. '
            + ('Mô tả dài. ' * 50 if 'tên dài' in name else ''),
            price,
            format=product_format,
            product_type=kind,
        )
        await database.set_product(product_id, active=active)
        products.append(
            {
                'id': product_id,
                'name': name,
                'price': price,
                'stock': stock,
                'type': kind,
                'format': product_format,
            }
        )
    await database.ensure_user(DEMO_ADMIN_ID, 'demo_admin', 'Quản trị viên UI Demo')

    async with database.connect() as connection:
        await connection.execute('BEGIN IMMEDIATE')
        await connection.executemany(
            """INSERT INTO users(user_id,username,full_name,language,created_at)
            VALUES(?,?,?,?,?)""",
            [
                (
                    user_id,
                    f'demo_customer_{index + 1:03d}',
                    f'{names[index % len(names)]} · Demo {index + 1:03d}',
                    'en' if index % 5 == 0 else 'vi',
                    now - (70 - index % 30) * 86400,
                )
                for index, user_id in enumerate(customers)
            ],
        )
        topup_counter = 0

        async def topup(user_id, amount, status, created, processed=None):
            nonlocal topup_counter
            topup_counter += 1
            reference = f'DEMO{topup_counter:09d}'
            cursor = await connection.execute(
                """INSERT INTO topups(user_id,amount,status,created_at,expires_at,reference,processed_at,processed_by)
                VALUES(?,?,?,?,?,?,?,?)""",
                (
                    user_id,
                    amount,
                    status,
                    created,
                    created + TOPUP_TTL_SECONDS,
                    reference,
                    processed,
                    DEMO_ADMIN_ID if processed else None,
                ),
            )
            return {
                'id': cursor.lastrowid,
                'reference': reference,
                'amount': amount,
                'created': created,
            }

        receipts = []
        receipt_counter = 0

        def receipt(
            status, reason, row=None, amount=None, reference=None, received=None, content=None
        ):
            nonlocal receipt_counter
            receipt_counter += 1
            reference = reference or (row['reference'] if row else None)
            receipts.append(
                (
                    f'DEMO-P2S-{receipt_counter:05d}',
                    'DEMO',
                    '0000000000',
                    f'DEMO-TXN-{receipt_counter:08d}',
                    f'demo-checksum-{receipt_counter}',
                    'IN',
                    amount if amount is not None else row['amount'],
                    content or f'DEMO ONLY {reference or "NO REFERENCE"}',
                    None,
                    row['id'] if row else None,
                    reference,
                    status,
                    reason,
                    received if received is not None else now - 10,
                )
            )

        for index, user_id in enumerate(customers):
            created = now - 35 * 86400 - index * 120
            row = await topup(user_id, 5_000_000, 'approved', created, created + 60)
            if index % 2 == 0:
                receipt('credited', 'matched', row, received=created + 60)
                await connection.execute(
                    'UPDATE topups SET processed_by=NULL WHERE id=?', (row['id'],)
                )

        pending = [
            await topup(
                user_id,
                [10000, 20000, 50000, 100000, 200000, 500000, 1000000, 10000000][index % 8],
                'pending',
                now - 180 - index * 3,
            )
            for index, user_id in enumerate(customers[:32])
        ]
        rejected = [
            await topup(
                customers[index],
                50000 + index * 10000,
                'rejected',
                now - 2 * 86400 - index * 600,
                now - 2 * 86400 - index * 600 + 60,
            )
            for index in range(12)
        ]
        expired = [
            await topup(
                customers[index], 100000 + index * 10000, 'expired', now - 86400 - index * 600
            )
            for index in range(16)
        ]
        reasons = [
            'amount_mismatch',
            'topup_not_found',
            'topup_rejected',
            'topup_expired',
            'ambiguous_reference',
        ]
        for index in range(35):
            reason = reasons[index % 5]
            if reason == 'amount_mismatch':
                row = pending[index % len(pending)]
                receipt('review', reason, row, amount=row['amount'] + 5000)
            elif reason == 'topup_rejected':
                receipt('review', reason, rejected[index % len(rejected)])
            elif reason == 'topup_expired':
                receipt('review', reason, expired[index % len(expired)])
            elif reason == 'ambiguous_reference':
                receipt(
                    'review',
                    reason,
                    amount=50000,
                    content=f'DEMO {pending[0]["reference"]} {pending[1]["reference"]}',
                )
            else:
                receipt('review', reason, amount=50000, reference=f'MISS{index:09d}')
        receipt(
            'already_approved',
            'already_approved',
            {'id': 1, 'reference': 'DEMO000000001', 'amount': 5000000},
        )
        receipt(
            'ignored', 'missing_reference', amount=25000, content='DEMO transfer with no reference'
        )
        await connection.executemany(
            """INSERT INTO pay2s_transactions(external_id,gateway,account_number,transaction_number,checksum,transfer_type,amount,content,payment_code,topup_id,reference,status,reason,received_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            receipts,
        )

        spent = {user_id: 0 for user_id in customers}
        sold = {product['id']: [] for product in products}
        today = datetime.fromtimestamp(now, LOCAL_TZ).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        order_ids = set()
        for age in range(29, -1, -1):
            start = int((today - timedelta(days=age)).timestamp())
            count = 4 + random_generator.randrange(7) + (29 - age) // 8
            for _ in range(count):
                latest = min(start + 18 * 3600, now - 60)
                stamp = random_generator.randint(min(start + 9 * 3600, latest), latest)
                product = random_generator.choice(products[:12])
                user_id, quantity = (
                    random_generator.choice(customers),
                    random_generator.randint(1, 8),
                )
                code = make_order_id(stamp)
                while code in order_ids:
                    code = make_order_id(stamp)
                order_ids.add(code)
                token = secrets.token_hex(12)
                await connection.execute(
                    'INSERT INTO quotes VALUES(?,?,?,?,?,?)',
                    (token, user_id, product['id'], quantity, product['price'], stamp + 600),
                )
                cursor = await connection.execute(
                    """INSERT INTO orders(order_id,quote_token,user_id,product_id,product_name,quantity,amount,created_at,delivered_at,format)
                    VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (
                        code,
                        token,
                        user_id,
                        product['id'],
                        product['name'],
                        quantity,
                        product['price'] * quantity,
                        stamp,
                        stamp + 15,
                        product['format'],
                    ),
                )
                sold[product['id']].extend([cursor.lastrowid] * quantity)
                spent[user_id] += product['price'] * quantity
        await connection.executemany(
            'UPDATE users SET total_topup=?, total_spent=?, balance=? WHERE user_id=?',
            [(5000000, amount, 5000000 - amount, user_id) for user_id, amount in spent.items()],
        )
        for product in products:
            assigned = [None] * product['stock'] + sold[product['id']]
            accounts = [
                demo_account(product['id'], index + 1, product['type'])
                for index in range(len(assigned))
            ]
            validate_accounts(
                product['format'],
                [dict(zip(INVENTORY_FIELDS, account.values())) for account in accounts],
            )
            columns = ','.join(INVENTORY_FIELDS)
            await connection.executemany(
                f'INSERT INTO inventory(product_id,product_type,{columns},order_id) VALUES({",".join("?" for _ in range(len(INVENTORY_FIELDS) + 3))})',
                [
                    (product['id'], product['type'], *account.values(), order)
                    for account, order in zip(accounts, assigned)
                ],
            )
        await connection.execute(
            'CREATE TABLE demo_metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL)'
        )
        await connection.executemany(
            'INSERT INTO demo_metadata VALUES(?,?)',
            [('profile', PROFILE), ('created_at', str(now))],
        )
        await connection.commit()

    key = await database.get_or_create_api_key(DEMO_ADMIN_ID)
    (directory / 'access-key.txt').write_text(key + '\n', encoding='utf-8')
    samples = directory / 'imports'
    samples.mkdir(exist_ok=True)
    for product in (products[0], products[4], products[-1]):
        rows = [
            dict(
                zip(
                    INVENTORY_FIELDS,
                    demo_account(product['id'], 100001 + index, product['type']).values(),
                )
            )
            for index in range(12)
        ]
        (samples / f'product-{product["id"]}-valid.txt').write_bytes(
            render_accounts(product['format'], rows)
        )
    (samples / 'product-1-duplicates.txt').write_bytes(
        render_accounts(
            products[0]['format'],
            [dict(zip(INVENTORY_FIELDS, demo_account(1, 1, products[0]['type']).values()))] * 3,
        )
    )
    (samples / 'product-1-invalid.txt').write_text(
        'missing-fields@example.com|invalid-row\n', encoding='utf-8'
    )
    return await summarize(database, directory)


async def summarize(database: Database, directory: Path) -> dict:
    async with database.connect() as connection:
        totals = dict(
            await (
                await connection.execute("""SELECT
            (SELECT COUNT(*) FROM products) products, (SELECT COUNT(*) FROM users) users,
            (SELECT COUNT(*) FROM inventory WHERE order_id IS NULL) stock,
            (SELECT COUNT(*) FROM inventory WHERE order_id IS NOT NULL) sold_accounts,
            (SELECT COUNT(*) FROM orders) orders, (SELECT COALESCE(SUM(amount),0) FROM orders) revenue,
            (SELECT COUNT(*) FROM topups WHERE status='pending') pending_topups,
            (SELECT COUNT(*) FROM pay2s_transactions WHERE status='review' OR (status='ignored' AND reason='missing_reference')) payment_issues""")
            ).fetchone()
        )
    result = {
        'profile': PROFILE,
        **totals,
        'database': database.path,
        'admin_key_file': str(directory / 'access-key.txt'),
        'import_samples': str(directory / 'imports'),
    }
    (directory / 'summary.json').write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8'
    )
    return result


def demo_config(directory: Path, port: int = 8001) -> Config:
    return Config(
        bot_token='123456:DEMO_OFFLINE_NO_TELEGRAM',
        admin_ids=frozenset({DEMO_ADMIN_ID}),
        database_path=str(directory.resolve() / 'shop.db'),
        shop_name='Bot Manager · UI Demo',
        admin_session_cookie='bot_manager_demo_session',
        demo_mode=True,
        api_port=port,
        api_base_url=f'http://127.0.0.1:{port}',
        manual_topups_enabled=False,
        pay2s_gateway='DEMO',
        bank_name='NGÂN HÀNG MÔ PHỎNG',
        bank_account='0000000000',
        bank_owner='UI DEMO',
    )
