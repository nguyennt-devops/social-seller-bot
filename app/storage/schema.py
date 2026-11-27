"""SQLite schema definitions, shared by initialization and migrations."""

BASE_SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    username TEXT NOT NULL,
    full_name TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'vi' CHECK(language IN ('vi', 'en')),
    balance INTEGER NOT NULL DEFAULT 0 CHECK(balance >= 0),
    total_topup INTEGER NOT NULL DEFAULT 0,
    total_spent INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    price INTEGER NOT NULL CHECK(price > 0),
    active INTEGER NOT NULL DEFAULT 1,
    deleted_at INTEGER,
    product_type TEXT NOT NULL DEFAULT 'default'
);
CREATE TABLE IF NOT EXISTS admin_web_sessions (
    session_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(user_id),
    key_hash TEXT NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_admin_session_expiry ON admin_web_sessions(expires_at);
CREATE TABLE IF NOT EXISTS quotes (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(user_id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity INTEGER NOT NULL CHECK(quantity >= 1),
    unit_price INTEGER NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS telegram_expiring_messages (
    chat_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    delete_at INTEGER NOT NULL,
    PRIMARY KEY(chat_id, message_id)
);
CREATE INDEX IF NOT EXISTS idx_telegram_message_expiry ON telegram_expiring_messages(delete_at);
CREATE TABLE IF NOT EXISTS order_processing (
    user_id INTEGER PRIMARY KEY,
    token TEXT NOT NULL UNIQUE,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT,
    quote_token TEXT NOT NULL UNIQUE REFERENCES quotes(token),
    user_id INTEGER NOT NULL REFERENCES users(user_id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    product_name TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    amount INTEGER NOT NULL CHECK(amount >= 0),
    created_at INTEGER NOT NULL,
    delivered_at INTEGER
);
CREATE TABLE IF NOT EXISTS order_warranties (
    replacement_id INTEGER PRIMARY KEY REFERENCES orders(id),
    original_id INTEGER NOT NULL REFERENCES orders(id),
    admin_id INTEGER NOT NULL REFERENCES users(user_id),
    request_id TEXT NOT NULL UNIQUE,
    sending_until INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_order_warranties_original ON order_warranties(original_id);
CREATE TABLE IF NOT EXISTS topups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reference TEXT,
    user_id INTEGER NOT NULL REFERENCES users(user_id),
    amount INTEGER NOT NULL CHECK(amount BETWEEN 10000 AND 10000000),
    method TEXT NOT NULL DEFAULT 'bank',
    usdt_amount TEXT,
    exchange_rate INTEGER,
    usdt_wallet TEXT,
    bank_account TEXT,
    bank_gateway TEXT,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN ('pending', 'approved', 'rejected', 'expired')),
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    processed_at INTEGER,
    processed_by INTEGER
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS api_keys (
    user_id INTEGER PRIMARY KEY REFERENCES users(user_id),
    key_hash TEXT NOT NULL UNIQUE,
    key_ciphertext TEXT,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS pay2s_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    external_id TEXT NOT NULL UNIQUE,
    gateway TEXT NOT NULL,
    account_number TEXT NOT NULL,
    transaction_number TEXT NOT NULL,
    checksum TEXT,
    transfer_type TEXT NOT NULL,
    amount INTEGER NOT NULL,
    content TEXT NOT NULL,
    payment_code TEXT,
    topup_id INTEGER,
    reference TEXT,
    status TEXT NOT NULL CHECK(status IN ('credited', 'ignored', 'review', 'already_approved')),
    reason TEXT NOT NULL,
    received_at INTEGER NOT NULL,
    UNIQUE(gateway, account_number, transaction_number)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_pay2s_checksum ON pay2s_transactions(checksum)
    WHERE checksum IS NOT NULL AND checksum <> '';
CREATE UNIQUE INDEX IF NOT EXISTS idx_pay2s_credited_topup ON pay2s_transactions(topup_id)
    WHERE status='credited';
CREATE TABLE IF NOT EXISTS payment_issue_resolutions (
    transaction_id INTEGER PRIMARY KEY REFERENCES pay2s_transactions(id),
    action TEXT NOT NULL CHECK(action IN ('credit', 'dismiss')),
    topup_id INTEGER REFERENCES topups(id),
    original_reason TEXT NOT NULL,
    note TEXT NOT NULL,
    admin_id INTEGER NOT NULL REFERENCES users(user_id),
    resolved_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id, id);
CREATE INDEX IF NOT EXISTS idx_topups_pending ON topups(status, user_id);
"""

INVENTORY_CREATE_SQL = """
    CREATE TABLE inventory (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product_id INTEGER NOT NULL REFERENCES products(id),
        product_type TEXT NOT NULL DEFAULT 'default',
        username TEXT NOT NULL DEFAULT '',
        password TEXT NOT NULL DEFAULT '',
        two_fa TEXT NOT NULL DEFAULT '',
        email TEXT NOT NULL DEFAULT '',
        email_password TEXT NOT NULL DEFAULT '',
        refresh_token TEXT NOT NULL DEFAULT '',
        client_id TEXT NOT NULL DEFAULT '',
        email_recovery TEXT NOT NULL DEFAULT '',
        recovery_password TEXT DEFAULT NULL,
        cookie TEXT,
        order_id INTEGER REFERENCES orders(id),
        CHECK(length(trim(username)) > 0 OR length(trim(email)) > 0)
    )
"""


INVENTORY_INDEX_SQL = (
    'CREATE INDEX IF NOT EXISTS idx_inventory_stock ON inventory(product_id, order_id)',
    'CREATE INDEX IF NOT EXISTS idx_inventory_order ON inventory(order_id, id)',
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_inventory_username
       ON inventory(product_id, username COLLATE NOCASE) WHERE username <> '' """,
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_inventory_email_only
       ON inventory(product_id, email COLLATE NOCASE) WHERE username = '' """,
)
