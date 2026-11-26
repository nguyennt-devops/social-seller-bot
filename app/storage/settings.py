"""Resolve persisted payment overrides against validated application defaults."""

from app.config import Config
from app.payments.usdt_bep20 import valid_bep20_address

INVENTORY_IMPORT_MAX_MB_KEY = 'inventory_import_max_mb'
DEFAULT_INVENTORY_IMPORT_MAX_MB = 10


def resolve_payment_settings(stored: dict[str, str], configuration: Config) -> dict:
    raw_rate = stored.get('usdt_vnd_rate', '').strip()
    try:
        rate = int(raw_rate)
        if not 1000 <= rate <= 1_000_000:
            rate = configuration.usdt_vnd_rate
    except ValueError:
        rate = configuration.usdt_vnd_rate
    wallet = stored.get('usdt_bep20_wallet', '').strip() or configuration.usdt_bep20_wallet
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
