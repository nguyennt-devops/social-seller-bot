import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[1]
PERSISTED_SETTING_KEYS = (
    'BOT_TOKEN',
    'ADMIN_IDS',
    'PAY2S_WEBHOOK_ENABLED',
    'PAY2S_WEBHOOK_TOKEN',
    'PAY2S_GATEWAY',
    'BANK_NAME',
    'BANK_ACCOUNT',
    'BANK_OWNER',
    'CLOUDFLARE_TUNNEL_TOKEN',
)


@dataclass(frozen=True)
class Config:
    bot_token: str
    admin_ids: frozenset[int]
    db_path: str = str(BASE_DIR / 'bot.db')
    shop_name: str = 'Social Account Store'
    support_username: str = ''
    bank_name: str = ''
    bank_account: str = ''
    bank_owner: str = ''
    welcome_note: str = ''
    warranty_text: str = 'Gửi mã đơn và mô tả lỗi cho hỗ trợ để được kiểm tra.'
    manual_topups_enabled: bool = False
    app_env: str = 'development'
    api_host: str = '127.0.0.1'
    api_port: int = 8000
    api_base_url: str = 'http://127.0.0.1:8000'
    platform_port: int = 8000
    pay2s_webhook_enabled: bool = False
    pay2s_webhook_token: str = ''
    pay2s_gateway: str = ''
    cloudflare_tunnel_token: str = ''
    max_concurrent_orders: int = 1
    order_processing_timeout: int = 300
    order_max_export_mb: int = 40
    order_zip_threshold_mb: int = 10

    @property
    def topups_enabled(self):
        return self.manual_topups_enabled or self.pay2s_webhook_enabled

    @property
    def support(self):
        return '@' + self.support_username if self.support_username else 'quản trị viên cửa hàng'

    @property
    def support_url(self):
        return 'https://t.me/' + self.support_username if self.support_username else ''

    @property
    def is_production(self):
        return self.app_env == 'production'

    @property
    def api_bind_host(self):
        return '0.0.0.0' if self.is_production else self.api_host

    @property
    def api_bind_port(self):
        return self.platform_port if self.is_production else self.api_port


def _port(name: str, value: str) -> int:
    try:
        port = int(value)
    except ValueError as exc:
        raise ValueError(f'{name} phải là số nguyên từ 1 đến 65535.') from exc
    if not 1 <= port <= 65535:
        raise ValueError(f'{name} phải từ 1 đến 65535.')
    return port


def _read_persisted_settings(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    try:
        with closing(sqlite3.connect(path)) as conn:
            rows = conn.execute(
                """
                SELECT key, value FROM settings
                WHERE key IN ({})
                """.format(','.join('?' for _ in PERSISTED_SETTING_KEYS)),
                PERSISTED_SETTING_KEYS,
            ).fetchall()
    except sqlite3.Error:
        return {}
    return {key: value for key, value in rows}


def _setting(name: str, persisted: dict[str, str], default: str = '') -> str:
    value = os.getenv(name, '').strip()
    if value and not (name == 'BOT_TOKEN' and value == 'put-your-bot-token-here'):
        return value
    return persisted.get(name, default).strip()


def persisted_settings(cfg: Config) -> dict[str, str]:
    """Return only sensitive/logic-critical settings that belong in SQLite."""
    values = {
        'BOT_TOKEN': cfg.bot_token,
        'ADMIN_IDS': ','.join(str(value) for value in sorted(cfg.admin_ids)),
        'PAY2S_WEBHOOK_ENABLED': str(cfg.pay2s_webhook_enabled).lower(),
        'PAY2S_WEBHOOK_TOKEN': cfg.pay2s_webhook_token,
        'PAY2S_GATEWAY': cfg.pay2s_gateway,
        'BANK_NAME': cfg.bank_name,
        'BANK_ACCOUNT': cfg.bank_account,
        'BANK_OWNER': cfg.bank_owner,
        'CLOUDFLARE_TUNNEL_TOKEN': cfg.cloudflare_tunnel_token,
    }
    return {key: value for key, value in values.items() if value}


def load_config() -> Config:
    load_dotenv(BASE_DIR / '.env')
    configured_db_path = os.getenv('DB_PATH', 'bot.db').strip()
    # Prevent stale deployments from recreating the retired database name.
    if Path(configured_db_path).name.casefold() == 'shopmail.db':
        configured_db_path = 'bot.db'
    db_path = Path(configured_db_path)
    if not db_path.is_absolute():
        db_path = BASE_DIR / db_path
    persisted = _read_persisted_settings(db_path)
    app_env = os.getenv('APP_ENV', 'development').strip().lower()
    app_env = {'dev': 'development', 'developer': 'development', 'prod': 'production'}.get(
        app_env, app_env
    )
    if app_env not in ('development', 'production'):
        raise ValueError('APP_ENV phải là development hoặc production.')
    token = _setting('BOT_TOKEN', persisted)
    if not token or token == 'put-your-bot-token-here':
        raise ValueError(
            'Chưa cấu hình BOT_TOKEN. Sao chép .env.example thành .env rồi điền token BotFather.'
        )
    try:
        admins = frozenset(
            int(x.strip()) for x in _setting('ADMIN_IDS', persisted).split(',') if x.strip()
        )
    except ValueError as exc:
        raise ValueError('ADMIN_IDS phải là một Telegram user ID dạng số.') from exc
    if len(admins) != 1 or any(x <= 0 for x in admins):
        raise ValueError('ADMIN_IDS phải chứa đúng một Telegram user ID hợp lệ.')
    api_base_url = (
        os.getenv('API_BASE_URL', '' if app_env == 'production' else Config.api_base_url)
        .strip()
        .rstrip('/')
    )
    if app_env == 'production' and not api_base_url:
        raise ValueError('Production cần API_BASE_URL là domain HTTPS công khai.')
    try:
        parsed_url = urlsplit(api_base_url)
        url_port = parsed_url.port
    except ValueError as exc:
        raise ValueError('API_BASE_URL không hợp lệ.') from exc
    if (
        parsed_url.scheme not in ('http', 'https')
        or not parsed_url.hostname
        or parsed_url.username
        or parsed_url.password
        or parsed_url.query
        or parsed_url.fragment
        or parsed_url.path
    ):
        raise ValueError(
            'API_BASE_URL phải là URL gốc http/https, không chứa thông tin đăng nhập, đường dẫn hay query.'
        )
    api_host, api_port, platform_port = Config.api_host, Config.api_port, Config.platform_port
    if app_env == 'production':
        hostname = parsed_url.hostname.lower()
        local_host = hostname == 'localhost' or hostname.endswith('.localhost')
        try:
            address = ip_address(hostname)
            local_host = local_host or address.is_loopback or address.is_unspecified
        except ValueError:
            pass
        if parsed_url.scheme != 'https' or url_port not in (None, 443) or local_host:
            raise ValueError(
                'Production cần API_BASE_URL là domain HTTPS công khai, không kèm cổng nội bộ.'
            )
        port_name, port_value = next(
            (
                (name, os.environ[name].strip())
                for name in ('SERVER_PORT', 'PORT')
                if os.getenv(name, '').strip()
            ),
            ('PORT', str(Config.platform_port)),
        )
        platform_port = _port(port_name, port_value)
    else:
        api_host = os.getenv('API_HOST', Config.api_host).strip()
        api_port = _port('API_PORT', os.getenv('API_PORT', str(Config.api_port)))
    bank = [_setting(k, persisted) for k in ('BANK_NAME', 'BANK_ACCOUNT', 'BANK_OWNER')]
    if any(bank) and not all(bank):
        raise ValueError('Cần điền đủ BANK_NAME, BANK_ACCOUNT, BANK_OWNER hoặc để trống cả ba.')
    pay2s_enabled = _setting('PAY2S_WEBHOOK_ENABLED', persisted, 'false').lower() == 'true'
    pay2s_token = _setting('PAY2S_WEBHOOK_TOKEN', persisted)
    pay2s_gateway = _setting('PAY2S_GATEWAY', persisted).upper()
    cloudflare_tunnel_token = _setting('CLOUDFLARE_TUNNEL_TOKEN', persisted)
    manual_topups_enabled = os.getenv('MANUAL_TOPUPS_ENABLED', 'false').lower() == 'true'
    if pay2s_enabled:
        if not pay2s_token or any(char.isspace() for char in pay2s_token):
            raise ValueError('Cần PAY2S_WEBHOOK_TOKEN lấy từ Hook Pay2S, không chứa khoảng trắng.')
        if not all(bank) or not pay2s_gateway:
            raise ValueError(
                'Bật Pay2S cần điền BANK_NAME, BANK_ACCOUNT, BANK_OWNER và PAY2S_GATEWAY.'
            )
    order_settings = {}
    for field, minimum, maximum in (
        ('max_concurrent_orders', 1, 8),
        ('order_processing_timeout', 30, 1800),
        ('order_max_export_mb', 1, 45),
        ('order_zip_threshold_mb', 1, 45),
    ):
        try:
            value = int(os.getenv(field.upper(), str(getattr(Config, field))))
        except ValueError as exc:
            raise ValueError(f'{field.upper()} phải là số nguyên.') from exc
        if not minimum <= value <= maximum:
            raise ValueError(f'{field.upper()} phải từ {minimum} đến {maximum}.')
        order_settings[field] = value
    if order_settings['order_zip_threshold_mb'] > order_settings['order_max_export_mb']:
        raise ValueError('ORDER_ZIP_THRESHOLD_MB không được vượt ORDER_MAX_EXPORT_MB.')
    return Config(
        bot_token=token,
        admin_ids=admins,
        db_path=str(db_path),
        shop_name=os.getenv('SHOP_NAME', 'Social Account Store')[:80],
        support_username=os.getenv('SUPPORT_USERNAME', '').strip().lstrip('@'),
        bank_name=bank[0],
        bank_account=bank[1],
        bank_owner=bank[2],
        welcome_note=os.getenv('WELCOME_NOTE', '')[:1500],
        warranty_text=os.getenv('WARRANTY_TEXT', Config.warranty_text)[:1500],
        manual_topups_enabled=manual_topups_enabled,
        app_env=app_env,
        api_host=api_host,
        api_port=api_port,
        api_base_url=api_base_url,
        platform_port=platform_port,
        pay2s_webhook_enabled=pay2s_enabled,
        pay2s_webhook_token=pay2s_token,
        pay2s_gateway=pay2s_gateway,
        cloudflare_tunnel_token=cloudflare_tunnel_token,
        **order_settings,
    )
