"""Map a product's named columns to pipe-delimited TXT deliveries."""

from collections.abc import Mapping, Sequence
from typing import Any

DEFAULT_PRODUCT_FORMAT = 'Username|Password|TwoFA|Email|EmailPassword|RefreshToken|ClientId|EmailRecovery|PasswordRecovery'

FIELD_ALIASES = {
    'username': 'username',
    'id': 'username',
    'login': 'username',
    'password': 'password',
    'pass': 'password',
    'twofa': 'two_fa',
    '2fa': 'two_fa',
    'email': 'email',
    'emailpassword': 'email_password',
    'refreshtoken': 'refresh_token',
    'clientid': 'client_id',
    'emailrecovery': 'email_recovery',
    'recoveryemail': 'email_recovery',
    'passwordrecovery': 'recovery_password',
    'recoverypassword': 'recovery_password',
    'cookie': 'cookie',
}


class ProductFormatError(ValueError):
    pass


def format_fields(value: str) -> tuple[str, ...]:
    labels = value.split('|')
    if not 1 <= len(labels) <= 10:
        raise ProductFormatError('Format cần từ 1 đến 10 trường, cách nhau bằng dấu |.')
    result = []
    for label in labels:
        key = label.strip().replace('_', '').lower()
        if not key or key not in FIELD_ALIASES:
            raise ProductFormatError(
                'Format có tên trường không hợp lệ. Ví dụ: Email|Password|RefreshToken|ClientId.'
            )
        result.append(FIELD_ALIASES[key])
    if len(set(result)) != len(result):
        raise ProductFormatError('Format không được lặp tên trường.')
    return tuple(result)


def normalize_format(value: str) -> str:
    format_fields(value)
    return '|'.join(label.strip() for label in value.split('|'))


def validate_account_fields(
    selected: tuple[str, ...], account: Mapping[str, Any], number: int
) -> None:
    for field in selected:
        cell = account[field]
        if field in ('recovery_password', 'cookie') and cell is None:
            continue
        if not isinstance(cell, str) or any(char in cell for char in ('|', '\n', '\r', '\x00')):
            raise ProductFormatError(
                f'Dòng {number}: dữ liệu xuất TXT không được chứa dấu | hoặc ký tự xuống dòng.'
            )


def validate_accounts(value: str, accounts: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    selected = format_fields(value)
    for number, account in enumerate(accounts, 1):
        validate_account_fields(selected, account, number)
    return selected


def render_accounts(
    value: str, accounts: Sequence[Mapping[str, Any]], *, omit_empty: bool = False
) -> bytes:
    selected = validate_accounts(value, accounts)
    lines = []
    for account in accounts:
        fields = [account[field] or '' for field in selected]
        if omit_empty:
            fields = [field for field in fields if field]
        lines.append('|'.join(fields) + '\n')
    text = ''.join(lines)
    return text.encode('utf-8')
