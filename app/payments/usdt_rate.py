"""Fetch and compute the live USDT/VND exchange rate from Binance P2P."""

from __future__ import annotations

from contextlib import nullcontext
from decimal import Decimal, InvalidOperation

import aiohttp

BINANCE_P2P_SEARCH_URL = 'https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search'
MIN_RANGE_VND = Decimal('150000')
MAX_RANGE_VND = Decimal('300000')
QUERY_AMOUNT_VND = '200000'
TOP_OFFERS = 5
RATE_SYNC_INTERVAL_SECONDS = 2 * 60 * 60.0
MIN_VALID_RATE = 1000
MAX_VALID_RATE = 1_000_000


class UsdtRateError(RuntimeError):
    """Raised when the external USDT/VND rate source is unavailable or malformed."""


def calculate_usdt_vnd_rate(entries: object) -> tuple[int, list[int]]:
    """Average top 5 SELL offers in the 150k-300k VND band and floor to nearest 100 VND."""
    if not isinstance(entries, list):
        raise UsdtRateError('Binance P2P response data must be a list')
    prices: list[int] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        adv = entry.get('adv')
        if not isinstance(adv, dict):
            continue
        try:
            min_amount = Decimal(str(adv['minSingleTransAmount']))
            max_amount = Decimal(str(adv['dynamicMaxSingleTransAmount']))
            price = Decimal(str(adv['price']))
        except (KeyError, InvalidOperation, ValueError):
            continue
        if min_amount <= MAX_RANGE_VND and max_amount >= MIN_RANGE_VND and price > 0:
            prices.append(int(price))
            if len(prices) >= TOP_OFFERS:
                break
    if not prices:
        raise UsdtRateError('No Binance P2P offers matched the 150,000-300,000 VND range')
    average = sum(prices) // len(prices)
    rounded = (average // 100) * 100
    if not MIN_VALID_RATE <= rounded <= MAX_VALID_RATE:
        raise UsdtRateError(f'Computed USDT/VND rate out of bounds: {rounded}')
    return rounded, prices


async def fetch_binance_p2p_usdt_rate(
    session: aiohttp.ClientSession | None = None,
) -> tuple[int, list[int]]:
    """Query Binance P2P public search API for USDT/VND SELL offers."""
    payload = {
        'asset': 'USDT',
        'fiat': 'VND',
        'merchantCheck': True,
        'page': 1,
        'rows': 20,
        'tradeType': 'SELL',
        'transAmount': QUERY_AMOUNT_VND,
    }
    context = (
        nullcontext(session)
        if session is not None
        else aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12))
    )
    try:
        async with (
            context as client,
            client.post(
                BINANCE_P2P_SEARCH_URL,
                json=payload,
                headers={'User-Agent': 'Mozilla/5.0'},
                allow_redirects=False,
            ) as response,
        ):
            if response.status != 200:
                raise UsdtRateError(f'Binance P2P returned HTTP {response.status}')
            body = await response.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as error:
        if isinstance(error, UsdtRateError):
            raise
        raise UsdtRateError('Binance P2P request failed') from None
    if not isinstance(body, dict) or body.get('code') != '000000' or not body.get('success'):
        raise UsdtRateError('Binance P2P returned an unsuccessful response')
    return calculate_usdt_vnd_rate(body.get('data'))
