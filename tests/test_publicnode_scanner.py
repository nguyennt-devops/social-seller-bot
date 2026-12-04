import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from app.payments.usdt_watcher import (
    BSC_RPC_URL,
    MIN_CONFIRMATIONS,
    TRANSFER_TOPIC,
    USDT_BEP20_CONTRACT,
    BscRpcError,
    ScanProgress,
    fetch_incoming_usdt_transfers,
)


class PublicNodeScannerTests(unittest.IsolatedAsyncioTestCase):
    wallet = '0x742d35cc6634c0532925a3b844bc454e4438f44e'
    block_hash = '0x' + 'b' * 64

    def transfer_log(self, **changes):
        return {
            'address': USDT_BEP20_CONTRACT,
            'topics': [
                TRANSFER_TOPIC,
                '0x' + '0' * 24 + '1' * 40,
                '0x' + '0' * 24 + self.wallet[2:],
            ],
            'transactionHash': '0x' + 'a' * 64,
            'blockHash': self.block_hash,
            'logIndex': '0x0',
            'data': '0x' + f'{10 * 10**18:064x}',
            'blockNumber': hex(9980),
            'blockTimestamp': '0x1',
            **changes,
        }

    def rpc_session(self, logs=None, *, chain='0x38', http_status=200, header=None, error=None):
        session = MagicMock()
        self.requests = []

        def post(url, *, json, allow_redirects):
            method, params = json['method'], json['params']
            self.requests.append((url, method, params, allow_redirects))
            results = {
                'eth_chainId': chain,
                'eth_blockNumber': hex(10000),
                'eth_getLogs': logs if logs is not None else [],
                'eth_getBlockByNumber': header
                if header is not None
                else {
                    'number': hex(9980),
                    'hash': self.block_hash,
                    'timestamp': hex(12345),
                },
            }
            payload = {'jsonrpc': '2.0', 'id': json['id'], 'result': results[method]}
            if method == 'eth_getLogs' and error:
                payload = {'jsonrpc': '2.0', 'id': json['id'], 'error': error}
            response = MagicMock(status=http_status)
            response.json = AsyncMock(return_value=payload)
            context = MagicMock()
            context.__aenter__ = AsyncMock(return_value=response)
            context.__aexit__ = AsyncMock(return_value=False)
            return context

        session.post.side_effect = post
        return session

    async def fetch(self, session, progress=None):
        # Keep most fixtures in one batch; a separate test checks range splitting.
        progress = progress if progress is not None else ScanProgress(after_block=9975)
        return await fetch_incoming_usdt_transfers(self.wallet, session=session, progress=progress)

    async def test_single_publicnode_url_without_api_key_and_real_timestamp(self):
        session = self.rpc_session([self.transfer_log()])
        transfers = await self.fetch(session)
        self.assertEqual(len(transfers), 1)
        self.assertEqual(transfers[0].timestamp, 12345)
        self.assertEqual(transfers[0].raw_amount, 10 * 10**18)
        for url, _, _, redirects in self.requests:
            self.assertEqual(url, BSC_RPC_URL)
            self.assertFalse(redirects)
        query = next(params[0] for _, method, params, _ in self.requests if method == 'eth_getLogs')
        self.assertEqual(query['toBlock'], hex(10000 - MIN_CONFIRMATIONS + 1))
        self.assertEqual(query['topics'], [TRANSFER_TOPIC, None, '0x' + '0' * 24 + self.wallet[2:]])
        session.get.assert_not_called()

    async def test_wrong_chain_stops_before_scanning(self):
        with self.assertRaisesRegex(BscRpcError, 'mainnet'):
            await self.fetch(self.rpc_session(chain='0x1'))
        self.assertEqual(len(self.requests), 1)

    async def test_multiple_events_share_one_header_lookup(self):
        session = self.rpc_session([self.transfer_log(), self.transfer_log(logIndex='0x1')])
        transfers = await self.fetch(session)
        self.assertEqual([transaction.log_index for transaction in transfers], [0, 1])
        self.assertEqual(
            sum(method == 'eth_getBlockByNumber' for _, method, _, _ in self.requests), 1
        )

    async def test_empty_batches_cover_range_without_gaps(self):
        progress = ScanProgress()
        self.assertEqual(await self.fetch(self.rpc_session(), progress), [])
        ranges = [params[0] for _, method, params, _ in self.requests if method == 'eth_getLogs']
        self.assertGreater(len(ranges), 1)
        for previous, current in zip(ranges, ranges[1:]):
            self.assertEqual(int(previous['toBlock'], 16) + 1, int(current['fromBlock'], 16))
        self.assertTrue(
            all(int(item['toBlock'], 16) - int(item['fromBlock'], 16) < 450 for item in ranges)
        )
        self.assertEqual(progress.scanned_block, 9989)

    async def test_wrong_contract_removed_unconfirmed_and_wrong_recipient_are_ignored(self):
        entry = self.transfer_log()
        logs = [
            self.transfer_log(address='0x' + '0' * 40),
            self.transfer_log(removed=True),
            self.transfer_log(blockNumber=hex(10000)),
            self.transfer_log(topics=[*entry['topics'][:2], '0x' + '0' * 64]),
        ]
        self.assertEqual(await self.fetch(self.rpc_session(logs)), [])

    async def test_malformed_event_aborts_without_advancing_cursor(self):
        for changes in ({'logIndex': None}, {'data': '0x1'}, {'transactionHash': 'invalid'}):
            progress = ScanProgress(after_block=9975)
            with self.subTest(changes=changes), self.assertRaises(BscRpcError):
                await self.fetch(self.rpc_session([self.transfer_log(**changes)]), progress)
            self.assertIsNone(progress.scanned_block)

    async def test_reorg_aborts_without_advancing_cursor(self):
        progress = ScanProgress(after_block=9975)
        session = self.rpc_session([self.transfer_log(blockHash='0x' + 'c' * 64)])
        with self.assertRaisesRegex(BscRpcError, 'block hash changed'):
            await self.fetch(session, progress)
        self.assertIsNone(progress.scanned_block)

    async def test_invalid_header_timestamp_is_not_estimated(self):
        header = {'number': hex(9980), 'hash': self.block_hash, 'timestamp': None}
        with self.assertRaises(BscRpcError):
            await self.fetch(self.rpc_session([self.transfer_log()], header=header))

    async def test_rpc_error_is_not_an_empty_scan(self):
        progress = ScanProgress(after_block=9975)
        session = self.rpc_session(error={'code': -32005, 'message': 'limit exceeded'})
        with self.assertRaises(BscRpcError):
            await self.fetch(session, progress)
        self.assertIsNone(progress.scanned_block)

    async def test_http_failure_does_not_fall_back(self):
        session = self.rpc_session(http_status=429)
        with self.assertRaisesRegex(BscRpcError, 'HTTP 429'):
            await self.fetch(session)
        self.assertEqual(session.post.call_count, 1)
        session.get.assert_not_called()

    async def test_potentially_truncated_response_does_not_advance_cursor(self):
        progress = ScanProgress(after_block=9975)
        with (
            patch('app.payments.usdt_watcher.MAX_LOGS_PER_BATCH', 1),
            self.assertRaisesRegex(BscRpcError, 'truncated'),
        ):
            await self.fetch(self.rpc_session([self.transfer_log()]), progress)
        self.assertIsNone(progress.scanned_block)
