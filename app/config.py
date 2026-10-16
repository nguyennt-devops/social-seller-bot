import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Config:
    bot_token: str
    admin_ids: frozenset[int]
    db_path: str = str(BASE_DIR / 'shopmail.db')
    shop_name: str = 'Social Account Store'
    support_username: str = ''
    bank_name: str = ''
    bank_account: str = ''
    bank_owner: str = ''
    welcome_note: str = ''
    warranty_text: str = 'Gửi mã đơn và mô tả lỗi cho hỗ trợ để được kiểm tra.'
    manual_topups_enabled: bool = False
    api_enabled: bool = True
    api_host: str = '127.0.0.1'
    api_port: int = 8000
    api_base_url: str = 'http://127.0.0.1:8000'
    pay2s_webhook_enabled: bool = False
    pay2s_webhook_token: str = ''
    pay2s_gateway: str = ''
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


def load_config() -> Config:
    load_dotenv(BASE_DIR / '.env')
    token = os.getenv('BOT_TOKEN', '').strip()
    if not token or token == 'put-your-bot-token-here':
        raise ValueError(
            'Chưa cấu hình BOT_TOKEN. Sao chép .env.example thành .env rồi điền token BotFather.'
        )
    try:
        admins = frozenset(
            int(x.strip()) for x in os.getenv('ADMIN_IDS', '').split(',') if x.strip()
        )
    except ValueError as exc:
        raise ValueError(
            'ADMIN_IDS phải là Telegram user ID dạng số, phân cách bằng dấu phẩy.'
        ) from exc
    if not admins or any(x <= 0 for x in admins):
        raise ValueError('Cần ít nhất một Telegram user ID hợp lệ trong ADMIN_IDS.')
    db_path = Path(os.getenv('DB_PATH', 'shopmail.db'))
    if not db_path.is_absolute():
        db_path = BASE_DIR / db_path
    api_base_url = os.getenv('API_BASE_URL', Config.api_base_url).strip().rstrip('/')
    parsed_url = urlsplit(api_base_url)
    if (
        parsed_url.scheme not in ('http', 'https')
        or not parsed_url.netloc
        or parsed_url.username
        or parsed_url.password
        or parsed_url.query
        or parsed_url.fragment
        or parsed_url.path
    ):
        raise ValueError(
            'API_BASE_URL phải là URL gốc http/https, không chứa thông tin đăng nhập, đường dẫn hay query.'
        )
    try:
        api_port = int(os.getenv('API_PORT', '8000'))
    except ValueError as exc:
        raise ValueError('API_PORT phải là số nguyên từ 1 đến 65535.') from exc
    if not 1 <= api_port <= 65535:
        raise ValueError('API_PORT phải từ 1 đến 65535.')
    bank = [os.getenv(k, '').strip() for k in ('BANK_NAME', 'BANK_ACCOUNT', 'BANK_OWNER')]
    if any(bank) and not all(bank):
        raise ValueError('Cần điền đủ BANK_NAME, BANK_ACCOUNT, BANK_OWNER hoặc để trống cả ba.')
    pay2s_enabled = os.getenv('PAY2S_WEBHOOK_ENABLED', 'false').lower() == 'true'
    pay2s_token = os.getenv('PAY2S_WEBHOOK_TOKEN', '').strip()
    pay2s_gateway = os.getenv('PAY2S_GATEWAY', '').strip().upper()
    api_enabled = os.getenv('API_ENABLED', 'true').lower() == 'true'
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
        api_enabled=api_enabled,
        api_host=os.getenv('API_HOST', '127.0.0.1').strip(),
        api_port=api_port,
        api_base_url=api_base_url,
        pay2s_webhook_enabled=pay2s_enabled,
        pay2s_webhook_token=pay2s_token,
        pay2s_gateway=pay2s_gateway,
        **order_settings,
    )
