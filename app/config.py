import os
from dataclasses import dataclass
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[1]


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
    demo_mode: bool = False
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
        raise ValueError(f'{name} phải là số nguyên từ 1 đến 65535.') from error
    if not 1 <= port <= 65535:
        raise ValueError(f'{name} phải từ 1 đến 65535.')
    return port


def load_config() -> Config:
    load_dotenv(BASE_DIR / '.env')
    application_environment = os.getenv('APP_ENV', 'development').strip().lower()
    application_environment = {
        'dev': 'development',
        'developer': 'development',
        'prod': 'production',
    }.get(application_environment, application_environment)
    if application_environment not in ('development', 'production'):
        raise ValueError('APP_ENV phải là development hoặc production.')
    api_enabled = os.getenv('API_ENABLED', 'true').lower() == 'true'
    token = os.getenv('BOT_TOKEN', '').strip()
    if not token or token == 'put-your-bot-token-here':
        raise ValueError(
            'Chưa cấu hình BOT_TOKEN. Sao chép .env.example thành .env rồi điền token BotFather.'
        )
    try:
        admins = frozenset(
            int(admin_identifier.strip())
            for admin_identifier in os.getenv('ADMIN_IDS', '').split(',')
            if admin_identifier.strip()
        )
    except ValueError as error:
        raise ValueError(
            'ADMIN_IDS phải là Telegram user ID dạng số, phân cách bằng dấu phẩy.'
        ) from error
    if not admins or any(admin_identifier <= 0 for admin_identifier in admins):
        raise ValueError('Cần ít nhất một Telegram user ID hợp lệ trong ADMIN_IDS.')
    database_path = Path(os.getenv('DB_PATH', 'shopmail.db'))
    if not database_path.is_absolute():
        database_path = BASE_DIR / database_path
    api_base_url = (
        os.getenv(
            'API_BASE_URL', '' if application_environment == 'production' else Config.api_base_url
        )
        .strip()
        .rstrip('/')
    )
    if application_environment == 'production' and api_enabled and not api_base_url:
        raise ValueError('Production cần API_BASE_URL là domain HTTPS công khai.')
    if not api_base_url and not api_enabled:
        api_base_url = Config.api_base_url
    try:
        parsed_url = urlsplit(api_base_url)
        url_port = parsed_url.port
    except ValueError as error:
        raise ValueError('API_BASE_URL không hợp lệ.') from error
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
    bank = [
        os.getenv(environment_variable, '').strip()
        for environment_variable in ('BANK_NAME', 'BANK_ACCOUNT', 'BANK_OWNER')
    ]
    if any(bank) and not all(bank):
        raise ValueError('Cần điền đủ BANK_NAME, BANK_ACCOUNT, BANK_OWNER hoặc để trống cả ba.')
    pay2s_enabled = os.getenv('PAY2S_WEBHOOK_ENABLED', 'false').lower() == 'true'
    pay2s_token = os.getenv('PAY2S_WEBHOOK_TOKEN', '').strip()
    pay2s_gateway = os.getenv('PAY2S_GATEWAY', '').strip().upper()
    manual_topups_enabled = os.getenv('MANUAL_TOPUPS_ENABLED', 'false').lower() == 'true'
    if pay2s_enabled:
        if not pay2s_token or any(char.isspace() for char in pay2s_token):
            raise ValueError('Cần PAY2S_WEBHOOK_TOKEN lấy từ Hook Pay2S, không chứa khoảng trắng.')
        if not all(bank) or not pay2s_gateway:
            raise ValueError(
                'Bật Pay2S cần điền BANK_NAME, BANK_ACCOUNT, BANK_OWNER và PAY2S_GATEWAY.'
            )
        if not api_enabled:
            raise ValueError('Bật Pay2S cần API_ENABLED=true để nhận webhook.')
    usdt_enabled = os.getenv('USDT_BEP20_ENABLED', 'false').lower() == 'true'
    usdt_wallet = os.getenv('USDT_BEP20_WALLET', '').strip()
    if usdt_wallet and (
        len(usdt_wallet) != 42
        or not usdt_wallet.startswith('0x')
        or any(character not in '0123456789abcdefABCDEF' for character in usdt_wallet[2:])
    ):
        raise ValueError('USDT_BEP20_WALLET phải là địa chỉ ví BEP-20 hợp lệ (0x + 40 ký tự hex).')
    try:
        usdt_rate = int(os.getenv('USDT_VND_RATE', str(Config.usdt_vnd_rate)))
    except ValueError as error:
        raise ValueError('USDT_VND_RATE phải là số nguyên dương.') from error
    if not 1000 <= usdt_rate <= 1_000_000:
        raise ValueError('USDT_VND_RATE phải từ 1000 đến 1000000.')
    try:
        usdt_interval = int(os.getenv('USDT_POLL_INTERVAL', str(Config.usdt_poll_interval)))
    except ValueError as error:
        raise ValueError('USDT_POLL_INTERVAL phải là số nguyên dương.') from error
    if not 2 <= usdt_interval <= 300:
        raise ValueError('USDT_POLL_INTERVAL phải từ 2 đến 300 giây.')
    order_settings = {}
    for field, minimum, maximum in (
        ('max_concurrent_orders', 1, 8),
        ('order_processing_timeout', 30, 1800),
        ('order_max_export_mb', 1, 45),
        ('order_zip_threshold_mb', 1, 45),
    ):
        try:
            value = int(os.getenv(field.upper(), str(getattr(Config, field))))
        except ValueError as error:
            raise ValueError(f'{field.upper()} phải là số nguyên.') from error
        if not minimum <= value <= maximum:
            raise ValueError(f'{field.upper()} phải từ {minimum} đến {maximum}.')
        order_settings[field] = value
    if order_settings['order_zip_threshold_mb'] > order_settings['order_max_export_mb']:
        raise ValueError('ORDER_ZIP_THRESHOLD_MB không được vượt ORDER_MAX_EXPORT_MB.')
    return Config(
        bot_token=token,
        admin_ids=admins,
        database_path=str(database_path),
        shop_name=os.getenv('SHOP_NAME', 'Social Account Store')[:80],
        support_username=os.getenv('SUPPORT_USERNAME', '').strip().lstrip('@'),
        bank_name=bank[0],
        bank_account=bank[1],
        bank_owner=bank[2],
        welcome_note=os.getenv('WELCOME_NOTE', '')[:1500],
        warranty_text=os.getenv('WARRANTY_TEXT', Config.warranty_text)[:1500],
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
        **order_settings,
    )
