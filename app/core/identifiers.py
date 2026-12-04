import secrets
import string
from datetime import datetime

from app.core.constants import LOCAL_TZ


def make_order_id(created_at: int) -> str:
    day = datetime.fromtimestamp(created_at, LOCAL_TZ).strftime('%Y%m%d')
    alphabet = string.ascii_uppercase + string.digits
    while True:
        suffix = ''.join(secrets.choice(alphabet) for _ in range(4))
        if any(char.isalpha() for char in suffix) and any(char.isdigit() for char in suffix):
            return f'ORD-{day}-{suffix}'


TOPUP_REFERENCE_PREFIX = 'BOT'
TOPUP_REFERENCE_SUFFIX_LENGTH = 10


def make_topup_reference() -> str:
    alphabet = string.ascii_uppercase + string.digits
    while True:
        suffix = ''.join(secrets.choice(alphabet) for _ in range(TOPUP_REFERENCE_SUFFIX_LENGTH))
        if any(char.isalpha() for char in suffix) and any(char.isdigit() for char in suffix):
            return f'{TOPUP_REFERENCE_PREFIX}{suffix}'
