import asyncio
import base64
import io
import unittest
from pathlib import Path
from unittest.mock import patch

import aiohttp
from aiohttp import web
from PIL import Image

from app.payments.vietqr import PaymentQRError, extract_qr_image, frame_qr_image, generate_bank_qr

# A plain QR from Pay2S's documented demo account; tests never contact Pay2S.
PNG = (Path(__file__).parent / 'fixtures' / 'pay2s-qr-plain.png').read_bytes()
RESULT = {
    'code': '00',
    'data': {'qrDataURL': 'data:image/png;base64,' + base64.b64encode(PNG).decode()},
}


class QRImageTests(unittest.TestCase):
    def test_base64_png_is_used_directly(self):
        self.assertEqual(extract_qr_image(RESULT), PNG)

    def test_failure_or_invalid_image_is_rejected(self):
        for result in (
            None,
            {'code': '01', 'desc': 'secret provider details'},
            {'code': '00'},
            {'code': '00', 'data': {'qrDataURL': 'https://example.com/qr.png'}},
            {'code': '00', 'data': {'qrDataURL': 'data:image/png;base64,!!!!'}},
            {'code': '00', 'data': {'qrDataURL': 'data:image/png;base64,aGVsbG8='}},
        ):
            with self.subTest(result=result), self.assertRaises(PaymentQRError) as error:
                extract_qr_image(result)
            self.assertNotIn('secret', str(error.exception))

    def test_white_card_preserves_qr_pixels_and_quiet_zone(self):
        original = Image.open(io.BytesIO(PNG)).convert('RGB')
        with Image.open(io.BytesIO(frame_qr_image(PNG))) as framed:
            self.assertEqual(framed.format, 'PNG')
            self.assertEqual(framed.n_frames, 1)
            self.assertGreater(framed.width, original.width)
            left = (framed.width - original.width) // 2
            top = (framed.height - original.height) // 2
            inner = framed.crop((left, top, left + original.width, top + original.height))
            self.assertEqual(inner.tobytes(), original.tobytes())
            self.assertEqual(framed.getpixel((left - 5, framed.height // 2)), (255, 255, 255))

    def test_bad_or_oversized_image_is_not_sent(self):
        with self.assertRaises(PaymentQRError):
            frame_qr_image(b'not an image')
        with patch('app.payments.vietqr.MAX_QR_IMAGE_PIXELS', 1), self.assertRaises(PaymentQRError):
            frame_qr_image(PNG)


class Pay2SQRClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.requests = []
        self.response = web.json_response(RESULT)
        self.delay = 0

        async def handle(request):
            self.requests.append((await request.json(), request.headers))
            await asyncio.sleep(self.delay)
            return self.response

        app = web.Application()
        app.router.add_post('/vietqr/generate', handle)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, '127.0.0.1', 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        self.url_patch = patch(
            'app.payments.vietqr.PAY2S_QR_URL', f'http://127.0.0.1:{port}/vietqr/generate'
        )
        self.url_patch.start()

    async def asyncTearDown(self):
        self.url_patch.stop()
        await self.runner.cleanup()

    async def generate(self):
        return await generate_bank_qr('0012345', 'SHOP', 'ACB', 20000, 'A1B2C3D4E5F6G')

    async def test_request_contract_and_no_authorization(self):
        self.assertEqual(await self.generate(), frame_qr_image(PNG))
        body, headers = self.requests[0]
        self.assertEqual(
            body,
            {
                'accountNo': '0012345',
                'accountName': 'SHOP',
                'bankCode': 'ACB',
                'addInfo': 'A1B2C3D4E5F6G',
                'amount': 20000,
                'maskAccount': False,
            },
        )
        self.assertNotIn('template', body)
        self.assertEqual(headers['Content-Type'], 'application/json')
        self.assertNotIn('Authorization', headers)

    async def test_http_and_provider_errors_do_not_expose_response(self):
        for response in (
            web.json_response({'desc': 'private details'}, status=500),
            web.json_response({'code': '01', 'desc': 'private details'}),
            web.Response(text='not json'),
        ):
            self.response = response
            with self.assertRaises(PaymentQRError) as error:
                await self.generate()
            self.assertNotIn('private details', str(error.exception))

    async def test_oversized_response_and_timeout_are_rejected(self):
        with (
            patch('app.payments.vietqr.MAX_QR_RESPONSE_BYTES', 12),
            self.assertRaises(PaymentQRError),
        ):
            await self.generate()
        self.delay = 0.1
        timeout = aiohttp.ClientTimeout(total=0.02)
        with (
            patch('app.payments.vietqr.aiohttp.ClientTimeout', return_value=timeout),
            self.assertRaises(PaymentQRError),
        ):
            await self.generate()
