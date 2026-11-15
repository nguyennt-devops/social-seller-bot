"""Read-only PublicNode integration probe, run manually rather than by unittest.

Usage:
    python -B tests/manual_publicnode.py
    python -B tests/manual_publicnode.py --wallet 0x... --blocks 20 --rounds 5
    python -B tests/manual_publicnode.py --report .runtime/publicnode-report.json

No app imports, API keys, database access, transfers, or production configuration changes.
Passing this probe confirms current functionality, not future availability or free quotas.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import aiohttp

RPC_URL = 'https://bsc-rpc.publicnode.com'
USDT_CONTRACT = '0x55d398326f99059ff775485246999027b3197955'
TRANSFER_TOPIC = '0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef'
CONFIRMATIONS = 12
ADDRESS_RE = re.compile(r'0x[0-9a-fA-F]{40}')
WORD_RE = re.compile(r'0x[0-9a-fA-F]{64}')


class ProbeError(RuntimeError):
    """The endpoint failed a check or returned insufficient evidence."""


class RpcClient:
    def __init__(self, session: aiohttp.ClientSession):
        self.session = session
        self.latencies: list[float] = []

    async def call(self, method: str, params: list):
        started = time.monotonic()
        request_id = len(self.latencies) + 1
        try:
            async with self.session.post(
                RPC_URL,
                json={'jsonrpc': '2.0', 'id': request_id, 'method': method, 'params': params},
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    raise ProbeError(f'{method}: HTTP {response.status}')
                payload = await response.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as error:
            raise ProbeError(f'{method}: {type(error).__name__}') from None
        finally:
            self.latencies.append(round((time.monotonic() - started) * 1000, 1))
        if not isinstance(payload, dict) or payload.get('id') != request_id:
            raise ProbeError(f'{method}: invalid JSON-RPC response or request ID')
        if payload.get('error'):
            raise ProbeError(f'{method}: RPC error {payload["error"]}')
        if 'result' not in payload:
            raise ProbeError(f'{method}: missing result')
        return payload['result']


def quantity(value: object) -> int:
    if not isinstance(value, str) or not re.fullmatch(r'0x[0-9a-fA-F]+', value):
        raise ProbeError('Invalid hexadecimal quantity in RPC response')
    return int(value, 16)


def event_id(logger: dict) -> tuple[str, int]:
    return logger['transactionHash'].lower(), quantity(logger['logIndex'])


def validate_logs(logs: object, first: int, last: int) -> list[dict]:
    if not isinstance(logs, list):
        raise ProbeError('eth_getLogs did not return a list')
    identities = set()
    for logger in logs:
        if not isinstance(logger, dict):
            raise ProbeError('Invalid log entry')
        topics = logger.get('topics')
        if (
            str(logger.get('address', '')).lower() != USDT_CONTRACT
            or logger.get('removed')
            or not isinstance(topics, list)
            or len(topics) != 3
            or str(topics[0]).lower() != TRANSFER_TOPIC
            or not all(isinstance(topic, str) and WORD_RE.fullmatch(topic) for topic in topics)
            or not all(topic[2:26] == '0' * 24 for topic in topics[1:])
        ):
            raise ProbeError('Wrong contract, topic, address padding, or removed log')
        for field in ('transactionHash', 'blockHash', 'data'):
            value = logger.get(field)
            if not isinstance(value, str) or not WORD_RE.fullmatch(value):
                raise ProbeError(f'Invalid {field} in Transfer log')
        if not first <= quantity(logger.get('blockNumber')) <= last:
            raise ProbeError('Log falls outside the requested confirmed block range')
        identity = event_id(logger)
        if identity in identities:
            raise ProbeError('Duplicate transactionHash + logIndex in response')
        identities.add(identity)
    return logs


async def scan_round(client: RpcClient, blocks: int, wallet: str | None) -> dict:
    tip = quantity(await client.call('eth_blockNumber', []))
    last = tip - CONFIRMATIONS + 1
    first = last - blocks + 1
    if first < 1:
        raise ProbeError('Not enough confirmed blocks')
    query = {
        'fromBlock': hex(first),
        'toBlock': hex(last),
        'address': USDT_CONTRACT,
        'topics': [TRANSFER_TOPIC],
    }
    logs = validate_logs(await client.call('eth_getLogs', [query]), first, last)
    if not logs:
        raise ProbeError('INCONCLUSIVE: no USDT logs; retry with a larger --blocks range')

    # Compare identical queries at fixed heights, avoiding a moving chain head.
    repeated = validate_logs(await client.call('eth_getLogs', [query]), first, last)
    original = {event_id(logger): logger for logger in logs}
    if {event_id(logger): logger for logger in repeated} != original:
        raise ProbeError('Repeated query returned different logs for the same blocks')

    # Require a positive recipient-filter test even if the user's wallet was idle.
    active_wallet = '0x' + logs[0]['topics'][2][-40:].lower()
    counts = {}
    for address in dict.fromkeys([active_wallet, wallet] if wallet else [active_wallet]):
        topic = '0x' + address[2:].rjust(64, '0')
        filtered = validate_logs(
            await client.call('eth_getLogs', [{**query, 'topics': [TRANSFER_TOPIC, None, topic]}]),
            first,
            last,
        )
        expected = {
            event_id(logger): logger for logger in logs if logger['topics'][2].lower() == topic
        }
        if {event_id(logger): logger for logger in filtered} != expected:
            raise ProbeError('Recipient filter returned missing, changed, or unrelated events')
        counts[address] = len(filtered)

    timestamps = []
    for block_number in sorted({quantity(logger['blockNumber']) for logger in logs}):
        block = await client.call('eth_getBlockByNumber', [hex(block_number), False])
        if not isinstance(block, dict) or quantity(block.get('number')) != block_number:
            raise ProbeError('Could not read the event block header')
        timestamp = quantity(block.get('timestamp'))
        if not 0 < timestamp <= int(time.time()) + 30:
            raise ProbeError('Invalid block timestamp; check the endpoint and local clock')
        if any(
            logger['blockHash'].lower() != str(block.get('hash', '')).lower()
            for logger in logs
            if quantity(logger['blockNumber']) == block_number
        ):
            raise ProbeError('Block hash changed during scan; retry before trusting results')
        timestamps.append(timestamp)

    return {
        'from_block': first,
        'to_block': last,
        'chain_tip': tip,
        'minimum_confirmations': CONFIRMATIONS,
        'transfer_events': len(logs),
        'sample_recipient': active_wallet,
        'recipient_event_counts': counts,
        'block_timestamps': timestamps,
        'checks': [
            'nonempty_usdt_logs',
            'repeat_consistency',
            'recipient_filter',
            'event_identity',
            'confirmed_block_range',
            'block_hash_and_timestamp',
        ],
    }


async def run(args: argparse.Namespace) -> dict:
    report = {
        'endpoint': RPC_URL,
        'checked_at': datetime.now(timezone.utc).isoformat(),
        'status': 'failed',
        'rounds': [],
        'scope': 'Read-only functional check; no guarantee of quotas or future availability.',
    }
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
        client = RpcClient(session)
        try:
            if quantity(await client.call('eth_chainId', [])) != 56:
                raise ProbeError('Endpoint is not BNB Smart Chain mainnet (56)')
            print(f'[PASS] chain_id=56 | {RPC_URL}')
            for index in range(args.rounds):
                result = await scan_round(client, args.blocks, args.wallet)
                report['rounds'].append(result)
                print(
                    f'[PASS] round {index + 1}/{args.rounds} | '
                    f'blocks={result["from_block"]}..{result["to_block"]} | '
                    f'USDT Transfer events={result["transfer_events"]} | '
                    'repeat/filter/block checks passed'
                )
                if args.wallet:
                    print(f'       wallet events={result["recipient_event_counts"][args.wallet]}')
                if index + 1 < args.rounds:
                    await asyncio.sleep(args.interval)
            report['status'] = 'passed'
        except (ProbeError, KeyError, TypeError) as error:
            report['error'] = str(error)
            print(f'[FAIL] {error}')
        report['requests'] = len(client.latencies)
        report['average_latency_ms'] = round(sum(client.latencies) / len(client.latencies), 1)
        report['max_latency_ms'] = max(client.latencies)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument('--wallet', help='Optional BEP-20 receiving address; no private key needed')
    parser.add_argument(
        '--blocks', type=int, default=6, help='Blocks per round (1-100, default: 6)'
    )
    parser.add_argument('--rounds', type=int, default=3, help='Rounds (1-20, default: 3)')
    parser.add_argument('--interval', type=float, default=2, help='Seconds between rounds (min: 1)')
    parser.add_argument('--report', type=Path, help='Optional path for a JSON report')
    args = parser.parse_args()
    if not 1 <= args.blocks <= 100 or not 1 <= args.rounds <= 20 or args.interval < 1:
        parser.error('Use --blocks 1-100, --rounds 1-20, and --interval >= 1')
    if args.wallet:
        args.wallet = args.wallet.strip().lower()
        if not ADDRESS_RE.fullmatch(args.wallet):
            parser.error('--wallet must be 0x followed by 40 hexadecimal characters')
    report = asyncio.run(run(args))
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        print(f'Report: {args.report}')
    print(
        f'{report["status"].upper()} | requests={report["requests"]} | '
        f'average={report["average_latency_ms"]}ms | max={report["max_latency_ms"]}ms'
    )
    print('Event counts are observed transfers, NOT a free-tier quota.')
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
