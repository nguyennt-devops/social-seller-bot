"""Resolve persisted configuration and payment overrides against validated defaults."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING

from app.payments.usdt_watcher import valid_bep20_address

if TYPE_CHECKING:
    from app.core.config import Config

INVENTORY_IMPORT_MAX_MB_KEY = 'inventory_import_max_mb'
DEFAULT_INVENTORY_IMPORT_MAX_MB = 10
_LEGACY_SETTING_KEYS = (
    'BANK_NAME',
    'BANK_ACCOUNT',
    'BANK_OWNER',
    'PAY2S_GATEWAY',
    'USDT_VND_RATE',
    'USDT_BEP20_ENABLED',
    'USDT_BEP20_WALLET',
)


def read_stored_config(path: Path, config_keys: Sequence[str], prefix: str) -> dict[str, str]:
    """Read persisted settings overrides synchronously during startup configuration."""
    if not path.exists():
        return {}
    uri = path.resolve().as_uri() + '?mode=ro'
    keys = {f'{prefix}{name.lower()}': name for name in config_keys}
    keys.update({name.lower(): name for name in _LEGACY_SETTING_KEYS})
    placeholders = ', '.join('?' for _ in keys)
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as connection:
        if not connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='settings'"
        ).fetchone():
            return {}
        rows = connection.execute(
            f'SELECT key, value FROM settings WHERE key IN ({placeholders})', tuple(keys)
        )
        stored = dict(rows)
        return {name: stored[key] for key, name in keys.items() if key in stored}


def resolve_payment_settings(stored: dict[str, str], configuration: Config) -> dict:
    raw_rate = stored.get('usdt_vnd_rate', '').strip()
    try:
        rate = int(raw_rate)
        if not 1000 <= rate <= 1_000_000:
            rate = configuration.usdt_vnd_rate
    except ValueError:
        rate = configuration.usdt_vnd_rate
    wallet = stored.get('usdt_bep20_wallet', configuration.usdt_bep20_wallet).strip()
    if wallet and not valid_bep20_address(wallet):
        wallet = (
            configuration.usdt_bep20_wallet
            if valid_bep20_address(configuration.usdt_bep20_wallet)
            else ''
        )
    raw_enabled = stored.get('usdt_bep20_enabled')
    if raw_enabled is not None:
        usdt_enabled = raw_enabled.strip().lower() == 'true'
    else:
        usdt_enabled = configuration.usdt_bep20_enabled
    usdt_ready = bool(usdt_enabled and wallet)
    bank_enabled = (
        stored.get('bank_topups_enabled', str(configuration.bank_topups_enabled)).lower() == 'true'
    )
    return {
        'bank_name': stored.get('bank_name', configuration.bank_name).strip(),
        'bank_account': stored.get('bank_account', configuration.bank_account).strip(),
        'bank_owner': stored.get('bank_owner', configuration.bank_owner).strip(),
        'pay2s_gateway': stored.get('pay2s_gateway', configuration.pay2s_gateway).strip().upper(),
        'usdt_vnd_rate': rate,
        'usdt_bep20_wallet': wallet.lower() if wallet else '',
        'usdt_bep20_enabled': usdt_enabled,
        'usdt_topups_enabled': usdt_ready,
        'bank_topups_enabled': bank_enabled,
        'topups_enabled': bank_enabled or usdt_ready,
    }
