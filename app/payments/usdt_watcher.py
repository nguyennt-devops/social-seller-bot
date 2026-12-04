"""USDT BEP-20 transfer scanner using a single public BSC JSON-RPC endpoint."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable
from contextlib import nullcontext, suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING

import aiohttp

from app.payments.usdt_rate import (
    RATE_SYNC_INTERVAL_SECONDS,
    UsdtRateError,
    fetch_binance_p2p_usdt_rate,
)

if TYPE_CHECKING:
    from app.core.config import Config
    from app.storage.database import Database

logger = logging.getLogger(__name__)

# Official Binance-Peg BSC-USD (USDT BEP-20) contract on BNB Smart Chain (Chain ID 56, 18 decimals)
USDT_BEP20_CONTRACT = '0x55d398326f99059ff775485246999027b3197955'
TRANSFER_TOPIC = '0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef'
BSC_RPC_URL = 'https://bsc-rpc.publicnode.com'
MIN_CONFIRMATIONS = 12
INITIAL_LOOKBACK_BLOCKS = 5000
SCAN_OVERLAP_BLOCKS = 12
LOG_BLOCK_BATCH_SIZE = 450
MAX_LOGS_PER_BATCH = 10000
WEI_PER_USDT = 10**18
USDT_AMOUNT_SCALE = 1000
USDT_AMOUNT_SLOTS = 1000
WEI_PER_USDT_UNIT = WEI_PER_USDT // USDT_AMOUNT_SCALE
_ADDRESS_RE = re.compile(r'^0x[0-9a-fA-F]{40}$')
_HASH_RE = re.compile(r'^0x[0-9a-fA-F]{64}$')


def valid_bep20_address(address: str) -> bool:
    return bool(_ADDRESS_RE.match((address or '').strip()))


def normalize_bep20_address(address: str) -> str:
    cleaned = (address or '').strip()
    if not valid_bep20_address(cleaned):
        raise ValueError('Địa chỉ ví BEP-20 phải bắt đầu bằng 0x và gồm 40 ký tự hex.')
    return cleaned.lower()


def wei_to_usdt_units(raw_amount: int) -> tuple[int, bool]:
    """Return thousandths of USDT and whether the amount is exactly representable."""
    if raw_amount <= 0:
        return 0, False
    units, remainder = divmod(raw_amount, WEI_PER_USDT_UNIT)
    return units, remainder == 0


def format_usdt_units(units: int) -> str:
    return f'{units // USDT_AMOUNT_SCALE}.{units % USDT_AMOUNT_SCALE:03d}'


def parse_usdt_units(amount: str) -> int:
    """Read stored two- or three-decimal quotes without rounding or floats."""
    if not re.fullmatch(r'[0-9]+\.[0-9]{2,3}', amount):
        raise ValueError('Invalid stored USDT amount')
    whole, fraction = amount.split('.')
    return int(whole) * USDT_AMOUNT_SCALE + int(fraction.ljust(3, '0'))


def format_usdt_wei(raw_amount: int) -> str:
    units, exact = wei_to_usdt_units(raw_amount)
    if exact:
        return format_usdt_units(units)
    whole, frac = divmod(raw_amount, WEI_PER_USDT)
    frac_str = f'{frac:018d}'.rstrip('0') or '00'
    if len(frac_str) < 3:
        frac_str = frac_str.ljust(3, '0')
    return f'{whole}.{frac_str}'


@dataclass(frozen=True)
class UsdtTransfer:
    tx_hash: str
    log_index: int
    from_address: str
    to_address: str
    raw_amount: int
    timestamp: int

    @property
    def external_id(self) -> str:
        return f'bep20:{self.tx_hash.lower()}:{self.log_index}'

    @property
    def usdt_amount(self) -> str:
        return format_usdt_wei(self.raw_amount)

    @property
    def exact_units(self) -> int | None:
        units, exact = wei_to_usdt_units(self.raw_amount)
        return units if exact and units > 0 else None


class BscRpcError(RuntimeError):
    """A PublicNode connection, JSON-RPC, or blockchain data failure."""


@dataclass
class ScanProgress:
    """The watcher commits the scanned block only after successful reconciliation."""

    after_block: int | None = None
    scanned_block: int | None = None


async def _request_rpc(session: aiohttp.ClientSession, method: str, params: list):
    try:
        async with session.post(
            BSC_RPC_URL,
            json={'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params},
            allow_redirects=False,
        ) as response:
            if response.status != 200:
                raise BscRpcError(f'PublicNode {method}: HTTP {response.status}')
            payload = await response.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError):
        raise BscRpcError(f'PublicNode {method}: connection or JSON response failed') from None
    if not isinstance(payload, dict) or payload.get('jsonrpc') != '2.0' or payload.get('id') != 1:
        raise BscRpcError(f'PublicNode {method}: invalid JSON-RPC response')
    if payload.get('error'):
        raise BscRpcError(f'PublicNode {method}: RPC request rejected')
    if 'result' not in payload:
        raise BscRpcError(f'PublicNode {method}: missing result')
    return payload['result']


def _hex_quantity(value: object) -> int:
    if not isinstance(value, str) or not re.fullmatch(r'0x[0-9a-fA-F]+', value):
        raise BscRpcError('PublicNode returned an invalid hexadecimal quantity')
    return int(value, 16)


def _parse_transfer(
    entry: object, wallet_topic: str, first_block: int, last_block: int, timestamp: int
) -> UsdtTransfer | None:
    if not isinstance(entry, dict):
        raise BscRpcError('PublicNode invalid log entry')
    if entry.get('removed') or str(entry.get('address', '')).lower() != USDT_BEP20_CONTRACT:
        return None
    topics = entry.get('topics')
    if not isinstance(topics, list) or len(topics) != 3:
        raise BscRpcError('PublicNode invalid Transfer topics')
    if str(topics[0]).lower() != TRANSFER_TOPIC or str(topics[2]).lower() != wallet_topic:
        return None
    try:
        tx_hash = entry['transactionHash'].lower()
        if not _HASH_RE.fullmatch(tx_hash) or not _HASH_RE.fullmatch(topics[1]):
            raise ValueError('Invalid transaction hash or sender topic')
        if not str(topics[1]).startswith('0x' + '0' * 24):
            raise ValueError('Invalid sender address padding')
        raw_data = entry['data']
        if not isinstance(raw_data, str) or not _HASH_RE.fullmatch(raw_data):
            raise ValueError('Invalid Transfer amount')
        block = _hex_quantity(entry['blockNumber'])
        log_index = _hex_quantity(entry['logIndex'])
        raw_amount = _hex_quantity(raw_data)
        if timestamp <= 0 or log_index < 0:
            raise ValueError('Invalid timestamp or event index')
    except (KeyError, ValueError, TypeError, AttributeError):
        raise BscRpcError('PublicNode incomplete or malformed Transfer log') from None
    if not first_block <= block <= last_block or raw_amount <= 0:
        return None
    return UsdtTransfer(
        tx_hash=tx_hash,
        log_index=log_index,
        from_address='0x' + topics[1][-40:].lower(),
        to_address='0x' + wallet_topic[-40:],
        raw_amount=raw_amount,
        timestamp=timestamp,
    )


async def _fetch_confirmed_transfers(
    session: aiohttp.ClientSession, wallet: str, progress: ScanProgress | None
) -> list[UsdtTransfer]:
    if _hex_quantity(await _request_rpc(session, 'eth_chainId', [])) != 56:
        raise BscRpcError('PublicNode is not BNB Smart Chain mainnet (56)')
    latest_block = _hex_quantity(await _request_rpc(session, 'eth_blockNumber', []))
    last_block = latest_block - MIN_CONFIRMATIONS + 1
    if last_block < 1:
        return []
    first_block = max(1, last_block - INITIAL_LOOKBACK_BLOCKS)
    if progress is not None and progress.after_block is not None:
        first_block = max(1, min(progress.after_block, last_block) - SCAN_OVERLAP_BLOCKS)
    wallet_topic = '0x' + wallet[2:].rjust(64, '0')
    transfers: list[UsdtTransfer] = []
    headers: dict[int, dict] = {}
    for start in range(first_block, last_block + 1, LOG_BLOCK_BATCH_SIZE):
        batch_end_block = min(start + LOG_BLOCK_BATCH_SIZE - 1, last_block)
        logs = await _request_rpc(
            session,
            'eth_getLogs',
            [
                {
                    'fromBlock': hex(start),
                    'toBlock': hex(batch_end_block),
                    'address': USDT_BEP20_CONTRACT,
                    'topics': [TRANSFER_TOPIC, None, wallet_topic],
                }
            ],
        )
        if not isinstance(logs, list) or len(logs) >= MAX_LOGS_PER_BATCH:
            raise BscRpcError('PublicNode log response invalid or potentially truncated')
        for entry in logs:
            if not isinstance(entry, dict):
                raise BscRpcError('PublicNode invalid log entry')
            if entry.get('removed') or str(entry.get('address', '')).lower() != USDT_BEP20_CONTRACT:
                continue
            topics = entry.get('topics')
            if not isinstance(topics, list) or len(topics) != 3:
                raise BscRpcError('PublicNode invalid Transfer topics')
            if str(topics[0]).lower() != TRANSFER_TOPIC or str(topics[2]).lower() != wallet_topic:
                continue
            block = _hex_quantity(entry.get('blockNumber'))
            if not start <= block <= batch_end_block:
                continue
            if block not in headers:
                header = await _request_rpc(session, 'eth_getBlockByNumber', [hex(block), False])
                if not isinstance(header, dict) or _hex_quantity(header.get('number')) != block:
                    raise BscRpcError('PublicNode invalid block header')
                headers[block] = header
            header = headers[block]
            block_hash = entry.get('blockHash')
            if (
                not isinstance(block_hash, str)
                or not _HASH_RE.fullmatch(block_hash)
                or block_hash.lower() != str(header.get('hash', '')).lower()
            ):
                raise BscRpcError('PublicNode block hash changed during scan; retry required')
            transfer = _parse_transfer(
                entry, wallet_topic, start, batch_end_block, _hex_quantity(header.get('timestamp'))
            )
            if transfer is not None:
                transfers.append(transfer)
    if progress is not None:
        progress.scanned_block = last_block
    return transfers


async def fetch_incoming_usdt_transfers(
    wallet: str,
    session: aiohttp.ClientSession | None = None,
    progress: ScanProgress | None = None,
) -> list[UsdtTransfer]:
    """Read confirmed incoming Transfer logs from PublicNode without an API key."""
    wallet = normalize_bep20_address(wallet)
    context = (
        nullcontext(session)
        if session is not None
        else aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
    )
    async with context as client:
        return await _fetch_confirmed_transfers(client, wallet, progress)


class UsdtBep20Watcher:
    """Poll BSC every 5 seconds only while there are active/recent pending USDT topups."""

    def __init__(
        self,
        configuration: Config,
        database: Database,
        notify_topup: Callable[[int, int, str], Awaitable[None]] | None = None,
        interval: float = 5.0,
    ):
        self.configuration = configuration
        self.database = database
        self.notify_topup = notify_topup
        self.interval = interval
        self._task: asyncio.Task | None = None
        self._stopped = asyncio.Event()
        self._session: aiohttp.ClientSession | None = None
        self._scan_wallet = ''
        self._scan_block: int | None = None
        self._last_rate_sync: float | None = None

    async def start(self, *_):
        if self._task is None or self._task.done():
            self._stopped.clear()
            if self._session is None or self._session.closed:
                self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
            self._task = asyncio.create_task(self._run())

    async def stop(self, *_):
        self._stopped.set()
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        if self._session is not None:
            await self._session.close()
            self._session = None

    async def poll_once(self) -> list[dict]:
        settings = await self.database.payment_settings(self.configuration)
        if not settings['usdt_bep20_enabled'] or not settings['usdt_bep20_wallet']:
            return []
        if not await self.database.has_active_usdt_topups():
            return []
        wallet = settings['usdt_bep20_wallet']
        progress = ScanProgress(
            after_block=self._scan_block if self._scan_wallet == wallet else None
        )
        transfers = await fetch_incoming_usdt_transfers(
            settings['usdt_bep20_wallet'],
            session=self._session,
            progress=progress,
        )
        if not transfers:
            self._scan_wallet, self._scan_block = wallet, progress.scanned_block
            return []
        credited = await self.database.apply_usdt_transfers(
            transfers, settings['usdt_bep20_wallet'], settings['usdt_vnd_rate']
        )
        self._scan_wallet, self._scan_block = wallet, progress.scanned_block
        if self.notify_topup is not None:
            for item in credited:
                try:
                    await self.notify_topup(item['user_id'], item['amount'], item['reference'])
                except Exception:
                    logger.warning(
                        'USDT topup credited but Telegram notification failed; topup=%s',
                        item['topup_id'],
                    )
        return credited

    async def sync_rate_once(self) -> int | None:
        settings = await self.database.payment_settings(self.configuration)
        if not settings['usdt_bep20_enabled']:
            return None
        rate, _ = await fetch_binance_p2p_usdt_rate(session=self._session)
        if rate != settings['usdt_vnd_rate']:
            await self.database.set_settings({'usdt_vnd_rate': str(rate)})
            logger.info('Updated USDT/VND rate from Binance P2P: %s VND', rate)
        return rate

    async def _run(self):
        while not self._stopped.is_set():
            now = time.monotonic()
            if (
                self._last_rate_sync is None
                or now - self._last_rate_sync >= RATE_SYNC_INTERVAL_SECONDS
            ):
                self._last_rate_sync = now
                try:
                    await self.sync_rate_once()
                except asyncio.CancelledError:
                    raise
                except (UsdtRateError, Exception) as error:
                    logger.warning('USDT/VND rate sync error: %s', error)
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                logger.warning('USDT BEP-20 watcher cycle error: %s', error)
            with suppress(TimeoutError):
                await asyncio.wait_for(self._stopped.wait(), timeout=self.interval)
