"""Pay2S VietQR API: request the transfer QR and extract its PNG image."""

from __future__ import annotations

import asyncio
import base64
import binascii
import io
import json

import aiohttp
from PIL import Image, ImageDraw, ImageFilter

PAY2S_QR_URL = 'https://api.pay2s.vn/vietqr/generate'
MAX_QR_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_QR_IMAGE_PIXELS = 2_000_000


class PaymentQRError(ValueError):
    """QR service unavailable or returned an unusable image; never expose its body."""


def extract_qr_image(result: object) -> bytes:
    if not isinstance(result, dict) or result.get('code') != '00':
        raise PaymentQRError('Pay2S không tạo được QR. Vui lòng thử lại.')
    data = result.get('data')
    url = data.get('qrDataURL') if isinstance(data, dict) else None
    prefix = 'data:image/png;base64,'
    if not isinstance(url, str) or not url.startswith(prefix) or len(url) > MAX_QR_RESPONSE_BYTES:
        raise PaymentQRError('Pay2S trả về ảnh QR không hợp lệ. Vui lòng thử lại.')
    try:
        image = base64.b64decode(url[len(prefix) :], validate=True)
    except (ValueError, binascii.Error) as exc:
        raise PaymentQRError('Pay2S trả về ảnh QR không hợp lệ. Vui lòng thử lại.') from exc
    if not image.startswith(bytes.fromhex('89504e470d0a1a0a')):
        raise PaymentQRError('Pay2S trả về ảnh QR không hợp lệ. Vui lòng thử lại.')
    return image


def frame_qr_image(image: bytes) -> bytes:
    """Place the provider's unscaled QR inside a plain white card."""
    try:
        with Image.open(io.BytesIO(image)) as opened:
            if opened.width * opened.height > MAX_QR_IMAGE_PIXELS:
                raise PaymentQRError('Ảnh QR từ Pay2S quá lớn. Vui lòng thử lại.')
            rgba = opened.convert('RGBA')
        qr = Image.new('RGBA', rgba.size, 'white')
        qr.alpha_composite(rgba)
        qr = qr.convert('RGB')
        outside, padding = 32, 16
        width, height = qr.width + 2 * (outside + padding), qr.height + 2 * (outside + padding)
        bounds = (outside, outside, width - outside - 1, height - outside - 1)
        card = Image.new('RGBA', (width, height), '#eff7ff')
        shadow = Image.new('RGBA', card.size)
        ImageDraw.Draw(shadow).rounded_rectangle(
            (bounds[0], bounds[1] + 8, bounds[2], bounds[3] + 8), radius=26, fill=(68, 124, 181, 35)
        )
        card.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(12)))
        ImageDraw.Draw(card).rounded_rectangle(
            bounds, radius=26, fill='white', outline='#c2ddff', width=2
        )
        card.paste(qr, (outside + padding, outside + padding))
        output = io.BytesIO()
        card.convert('RGB').save(output, format='PNG')
        return output.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        if isinstance(exc, PaymentQRError):
            raise
        raise PaymentQRError('Pay2S trả về ảnh QR không hợp lệ. Vui lòng thử lại.') from exc


async def generate_payment_qr(
    account: str, owner: str, bank_code: str, amount: int, reference: str
) -> bytes:
    body = {
        'accountNo': account,
        'accountName': owner,
        'bankCode': bank_code,
        'addInfo': reference,
        'amount': amount,
        'maskAccount': False,
    }
    try:
        # This public QR API does not use the Pay2S webhook token or customer API keys.
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as session:
            async with session.post(PAY2S_QR_URL, json=body, allow_redirects=False) as response:
                if response.status != 200:
                    raise PaymentQRError('Chưa tạo được QR từ Pay2S. Vui lòng thử lại.')
                raw = bytearray()
                async for chunk in response.content.iter_chunked(64 * 1024):
                    raw.extend(chunk)
                    if len(raw) > MAX_QR_RESPONSE_BYTES:
                        raise PaymentQRError('Ảnh QR từ Pay2S quá lớn. Vui lòng thử lại.')
                result = json.loads(raw)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
        if isinstance(exc, PaymentQRError):
            raise
        raise PaymentQRError('Chưa kết nối được Pay2S để tạo QR. Vui lòng thử lại.') from exc
    return await asyncio.to_thread(frame_qr_image, extract_qr_image(result))
