import asyncio
import io
import unittest
from unittest.mock import patch

import zxingcpp
from PIL import Image

from app.payments.vietqr import (
    PaymentQRError,
    _cached_usdt_qr,
    generate_usdt_qr,
    render_usdt_qr_png,
)


class UsdtQRTests(unittest.TestCase):
    def test_final_qr_with_badge_decodes_to_exact_wallet(self):
        for wallet in (
            '0x742d35cc6634c0532925a3b844bc454e4438f44e',
            '0x52908400098527886E0F7030069857D2E4169EE7',
            '0x' + 'f' * 40,
        ):
            with self.subTest(wallet=wallet):
                with Image.open(io.BytesIO(render_usdt_qr_png(wallet))) as image:
                    decoded = zxingcpp.read_barcodes(image)
                self.assertEqual([code.text for code in decoded], [wallet])

    def test_resized_rotated_and_jpeg_images_remain_readable(self):
        wallet = '0x742d35cc6634c0532925a3b844bc454e4438f44e'
        with Image.open(io.BytesIO(render_usdt_qr_png(wallet))) as image:
            for size in (240, 320, image.width):
                for angle in (0, 90, 180, 270):
                    with self.subTest(size=size, angle=angle):
                        reduced = image.resize((size, size), Image.Resampling.LANCZOS)
                        output = io.BytesIO()
                        reduced.rotate(angle).save(output, format='JPEG', quality=70)
                        with Image.open(io.BytesIO(output.getvalue())) as compressed:
                            decoded = zxingcpp.read_barcodes(compressed)
                        self.assertEqual([code.text for code in decoded], [wallet])

    def test_invalid_wallet_is_rejected_before_rendering(self):
        for address in ('', 'not-a-wallet', '0x' + 'g' * 40, '0x' + 'a' * 39):
            with self.subTest(address=address), self.assertRaises(PaymentQRError):
                render_usdt_qr_png(address)


class UsdtQRCacheTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _cached_usdt_qr.cache_clear()
        self.addCleanup(_cached_usdt_qr.cache_clear)
        self.wallet = '0x742d35cc6634c0532925a3b844bc454e4438f44e'

    async def test_same_wallet_is_rendered_once_for_concurrent_and_later_requests(self):
        with patch('app.payments.vietqr.render_usdt_qr_png', return_value=b'png') as render:
            results = await asyncio.gather(*(generate_usdt_qr(self.wallet) for _ in range(20)))
            results.append(await generate_usdt_qr('  ' + self.wallet + '  '))
        self.assertEqual(results, [b'png'] * 21)
        render.assert_called_once_with(self.wallet)

    async def test_changed_wallet_replaces_cached_image(self):
        other_wallet = '0x' + 'f' * 40
        with patch(
            'app.payments.vietqr.render_usdt_qr_png', side_effect=[b'first', b'second']
        ) as render:
            self.assertEqual(await generate_usdt_qr(self.wallet), b'first')
            self.assertEqual(await generate_usdt_qr(other_wallet), b'second')
            self.assertEqual(await generate_usdt_qr(other_wallet), b'second')
        self.assertEqual(render.call_count, 2)
        self.assertEqual(_cached_usdt_qr.cache_info().currsize, 1)

    async def test_render_failure_is_not_cached_and_can_be_retried(self):
        with patch(
            'app.payments.vietqr.render_usdt_qr_png',
            side_effect=[PaymentQRError('failed'), b'png'],
        ) as render:
            with self.assertRaises(PaymentQRError):
                await generate_usdt_qr(self.wallet)
            self.assertEqual(await generate_usdt_qr(self.wallet), b'png')
            self.assertEqual(await generate_usdt_qr(self.wallet), b'png')
        self.assertEqual(render.call_count, 2)
