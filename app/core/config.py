import os
from dataclasses import dataclass
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

from app.storage.settings_repo import read_stored_config

BASE_DIR = Path(__file__).resolve().parents[2]

DATABASE_CONFIG_KEYS = (
    'SHOP_NAME',
    'SUPPORT_USERNAME',
    'WELCOME_NOTE',
    'WARRANTY_TEXT',
    'MANUAL_TOPUPS_ENABLED',
    'BANK_NAME',
    'BANK_ACCOUNT',
    'BANK_OWNER',
    'PAY2S_GATEWAY',
    'PAY2S_WEBHOOK_ENABLED',
    'API_ENABLED',
    'API_BASE_URL',
    'API_HOST',
    'API_PORT',
    'TUNNEL_TRANSPORT_PROTOCOL',
    'USDT_POLL_INTERVAL',
    'USDT_VND_RATE',
    'USDT_BEP20_ENABLED',
    'USDT_BEP20_WALLET',
    'MAX_CONCURRENT_ORDERS',
    'ORDER_PROCESSING_TIMEOUT',
    'ORDER_MAX_EXPORT_MB',
    'ORDER_ZIP_THRESHOLD_MB',
)
DATABASE_CONFIG_PREFIX = 'config.'


@dataclass(frozen=True)
class Config:
    bot_token: str
    admin_ids: frozenset[int]
    database_path: str = str(BASE_DIR / 'shopmail.db')
    shop_name: str = 'Social Account Store'
    support_username: str = ''
    bank_name: str = ''
    bank_account: str = ''
    bank_owner: str = ''
    welcome_note: str = ''
    warranty_text: str = 'Gửi mã đơn và mô tả lỗi cho hỗ trợ để được kiểm tra.'
    manual_topups_enabled: bool = False
    api_enabled: bool = True
    application_environment: str = 'development'
    admin_session_cookie: str = 'bot_manager_session'
    api_host: str = '127.0.0.1'
    api_port: int = 8000
    api_base_url: str = 'http://127.0.0.1:8000'
    platform_port: int = 8000
    pay2s_webhook_enabled: bool = False
    pay2s_webhook_token: str = ''
    pay2s_gateway: str = ''
    usdt_bep20_enabled: bool = False
    usdt_bep20_wallet: str = ''
    usdt_vnd_rate: int = 25500
    usdt_poll_interval: int = 5
    max_concurrent_orders: int = 1
    order_processing_timeout: int = 300
    order_max_export_mb: int = 40
    order_zip_threshold_mb: int = 10
    tunnel_transport_protocol: str = 'http2'
    r2_backup_enabled: bool = False
    r2_account_id: str = ''
    r2_endpoint_url: str = ''
    r2_bucket: str = ''
    r2_access_key_id: str = ''
    r2_secret_access_key: str = ''
    r2_backup_prefix: str = 'backups'
    r2_backup_interval_hours: int = 5

    @property
    def bank_topups_enabled(self):
        return self.manual_topups_enabled or self.pay2s_webhook_enabled

    @property
    def topups_enabled(self):
        return self.bank_topups_enabled or self.usdt_bep20_enabled

    @property
    def support(self):
        return '@' + self.support_username if self.support_username else 'quản trị viên cửa hàng'

    @property
    def support_url(self):
        return 'https://t.me/' + self.support_username if self.support_username else ''

    @property
    def is_production(self):
        return self.application_environment == 'production'

    @property
    def api_bind_host(self):
        return '0.0.0.0' if self.is_production else self.api_host

    @property
    def api_bind_port(self):
        return self.platform_port if self.is_production else self.api_port


def _port(name: str, value: str) -> int:
    try:
        port = int(value)
    except ValueError as error:
        raise ValueError(f'{name} must be an integer between 1 and 65535.') from error
    if not 1 <= port <= 65535:
        raise ValueError(f'{name} must be between 1 and 65535.')
    return port


def _read_database_config(path: Path) -> dict[str, str]:
    return read_stored_config(path, DATABASE_CONFIG_KEYS, DATABASE_CONFIG_PREFIX)


def load_config() -> Config:
    load_dotenv(BASE_DIR / '.env')
    application_environment = os.getenv('APP_ENV', 'development').strip().lower()
    application_environment = {
        'dev': 'development',
        'developer': 'development',
        'prod': 'production',
    }.get(application_environment, application_environment)
    if application_environment not in ('development', 'production'):
        raise ValueError('APP_ENV must be development or production.')
    token = os.getenv('BOT_TOKEN', '').strip()
    if not token or token == 'put-your-bot-token-here':
        raise ValueError(
            'BOT_TOKEN is not configured. Copy .env.example to .env and set your BotFather token.'
        )
    try:
        admins = frozenset(
            int(admin_identifier.strip())
            for admin_identifier in os.getenv('ADMIN_IDS', '').split(',')
            if admin_identifier.strip()
        )
    except ValueError as error:
        raise ValueError(
            'ADMIN_IDS must be a comma-separated list of numeric Telegram user IDs.'
        ) from error
    if not admins or any(admin_identifier <= 0 for admin_identifier in admins):
        raise ValueError('ADMIN_IDS must contain at least one positive Telegram user ID.')
    database_path = Path(os.getenv('DB_PATH', 'shopmail.db'))
    if not database_path.is_absolute():
        database_path = BASE_DIR / database_path
    stored_config = _read_database_config(database_path)

    def config_value(name: str, default: str = '') -> str:
        return stored_config.get(name, os.getenv(name, default))

    def numeric_setting(name: str, minimum: int, maximum: int) -> int:
        setting = name.upper()
        raw = config_value(setting, str(getattr(Config, name)))
        try:
            value = int(raw)
        except ValueError as error:
            raise ValueError(f'{setting} must be an integer.') from error
        if not minimum <= value <= maximum:
            raise ValueError(f'{setting} must be between {minimum} and {maximum}.')
        return value

    api_enabled = config_value('API_ENABLED', 'true').lower() == 'true'
    api_base_url = (
        config_value(
            'API_BASE_URL', '' if application_environment == 'production' else Config.api_base_url
        )
        .strip()
        .rstrip('/')
    )
    if application_environment == 'production' and api_enabled and not api_base_url:
        raise ValueError('Production requires API_BASE_URL to be a public HTTPS domain.')
    if not api_base_url and not api_enabled:
        api_base_url = Config.api_base_url
    try:
        parsed_url = urlsplit(api_base_url)
        url_port = parsed_url.port
    except ValueError as error:
        raise ValueError('API_BASE_URL is invalid.') from error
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
            'API_BASE_URL must be an origin http/https URL without credentials, path, or query.'
        )
    api_host, api_port, platform_port = Config.api_host, Config.api_port, Config.platform_port
    if application_environment == 'production':
        if api_enabled:
            hostname = parsed_url.hostname.lower()
            local_host = hostname == 'localhost' or hostname.endswith('.localhost')
            try:
                address = ip_address(hostname)
                local_host = local_host or address.is_loopback or address.is_unspecified
            except ValueError:
                pass
            if parsed_url.scheme != 'https' or url_port not in (None, 443) or local_host:
                raise ValueError(
                    'Production requires API_BASE_URL to be a public HTTPS domain without an internal port.'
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
        api_host = config_value('API_HOST', Config.api_host).strip()
        api_port = _port('API_PORT', config_value('API_PORT', str(Config.api_port)))
    bank = [
        config_value(environment_variable).strip()
        for environment_variable in ('BANK_NAME', 'BANK_ACCOUNT', 'BANK_OWNER')
    ]
    if any(bank) and not all(bank):
        raise ValueError(
            'BANK_NAME, BANK_ACCOUNT, and BANK_OWNER must all be set or all left empty.'
        )
    pay2s_enabled = config_value('PAY2S_WEBHOOK_ENABLED', 'false').lower() == 'true'
    pay2s_token = os.getenv('PAY2S_WEBHOOK_TOKEN', '').strip()
    pay2s_gateway = config_value('PAY2S_GATEWAY').strip().upper()
    manual_topups_enabled = config_value('MANUAL_TOPUPS_ENABLED', 'false').lower() == 'true'
    if pay2s_enabled:
        if not pay2s_token or any(char.isspace() for char in pay2s_token):
            raise ValueError('PAY2S_WEBHOOK_TOKEN is required and must not contain whitespace.')
        if not all(bank) or not pay2s_gateway:
            raise ValueError(
                'Enabling Pay2S requires BANK_NAME, BANK_ACCOUNT, BANK_OWNER, and PAY2S_GATEWAY.'
            )
        if not api_enabled:
            raise ValueError('Enabling Pay2S requires API_ENABLED=true to receive webhooks.')
    usdt_enabled = config_value('USDT_BEP20_ENABLED', 'false').lower() == 'true'
    usdt_wallet = config_value('USDT_BEP20_WALLET').strip()
    if usdt_wallet and (
        len(usdt_wallet) != 42
        or not usdt_wallet.startswith('0x')
        or any(character not in '0123456789abcdefABCDEF' for character in usdt_wallet[2:])
    ):
        raise ValueError('USDT_BEP20_WALLET must be a valid BEP-20 address (0x + 40 hex chars).')
    usdt_rate = numeric_setting('usdt_vnd_rate', 1000, 1_000_000)
    usdt_interval = numeric_setting('usdt_poll_interval', 2, 300)
    order_settings = {
        'max_concurrent_orders': numeric_setting('max_concurrent_orders', 1, 8),
        'order_processing_timeout': numeric_setting('order_processing_timeout', 30, 1800),
        'order_max_export_mb': numeric_setting('order_max_export_mb', 1, 45),
        'order_zip_threshold_mb': numeric_setting('order_zip_threshold_mb', 1, 45),
    }
    if order_settings['order_zip_threshold_mb'] > order_settings['order_max_export_mb']:
        raise ValueError('ORDER_ZIP_THRESHOLD_MB must not exceed ORDER_MAX_EXPORT_MB.')
    r2_backup_enabled = os.getenv('R2_BACKUP_ENABLED', 'false').strip().lower() == 'true'
    r2_account_id = os.getenv('R2_ACCOUNT_ID', '').strip()
    r2_endpoint_url = os.getenv('R2_ENDPOINT_URL', '').strip().rstrip('/')
    r2_bucket = os.getenv('R2_BUCKET', '').strip()
    r2_access_key_id = os.getenv('R2_ACCESS_KEY_ID', '').strip()
    r2_secret_access_key = os.getenv('R2_SECRET_ACCESS_KEY', '').strip()
    r2_backup_prefix = os.getenv('R2_BACKUP_PREFIX', Config.r2_backup_prefix).strip().strip('/')
    r2_backup_interval_hours = numeric_setting('r2_backup_interval_hours', 1, 168)
    if r2_backup_enabled and not (
        (r2_account_id or r2_endpoint_url)
        and r2_bucket
        and r2_access_key_id
        and r2_secret_access_key
    ):
        raise ValueError(
            'R2_BACKUP_ENABLED=true requires R2_ACCOUNT_ID (or R2_ENDPOINT_URL), '
            'R2_BUCKET, R2_ACCESS_KEY_ID, and R2_SECRET_ACCESS_KEY.'
        )
    return Config(
        bot_token=token,
        admin_ids=admins,
        database_path=str(database_path),
        shop_name=config_value('SHOP_NAME', Config.shop_name)[:80],
        support_username=config_value('SUPPORT_USERNAME').strip().lstrip('@'),
        bank_name=bank[0],
        bank_account=bank[1],
        bank_owner=bank[2],
        welcome_note=config_value('WELCOME_NOTE')[:1500],
        warranty_text=config_value('WARRANTY_TEXT', Config.warranty_text)[:1500],
        manual_topups_enabled=manual_topups_enabled,
        api_enabled=api_enabled,
        application_environment=application_environment,
        api_host=api_host,
        api_port=api_port,
        api_base_url=api_base_url,
        platform_port=platform_port,
        pay2s_webhook_enabled=pay2s_enabled,
        pay2s_webhook_token=pay2s_token,
        pay2s_gateway=pay2s_gateway,
        usdt_bep20_enabled=usdt_enabled,
        usdt_bep20_wallet=usdt_wallet.lower(),
        usdt_vnd_rate=usdt_rate,
        usdt_poll_interval=usdt_interval,
        tunnel_transport_protocol=config_value(
            'TUNNEL_TRANSPORT_PROTOCOL', Config.tunnel_transport_protocol
        ),
        r2_backup_enabled=r2_backup_enabled,
        r2_account_id=r2_account_id,
        r2_endpoint_url=r2_endpoint_url,
        r2_bucket=r2_bucket,
        r2_access_key_id=r2_access_key_id,
        r2_secret_access_key=r2_secret_access_key,
        r2_backup_prefix=r2_backup_prefix,
        r2_backup_interval_hours=r2_backup_interval_hours,
        **order_settings,
    )
