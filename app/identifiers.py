import secrets
import string
from datetime import datetime

from app.constants import LOCAL_TZ


def make_order_id(created_at: int) -> str:
    day = datetime.fromtimestamp(created_at, LOCAL_TZ).strftime('%Y%m%d')
    alphabet = string.ascii_uppercase + string.digits
    while True:
        suffix = ''.join(secrets.choice(alphabet) for _ in range(4))
        if any(char.isalpha() for char in suffix) and any(char.isdigit() for char in suffix):
            return f'ORD-{day}-{suffix}'


def make_topup_reference() -> str:
    alphabet = string.ascii_uppercase + string.digits
    while True:
        reference = ''.join(secrets.choice(alphabet) for _ in range(13))
        if any(char.isalpha() for char in reference) and any(char.isdigit() for char in reference):
            return reference
