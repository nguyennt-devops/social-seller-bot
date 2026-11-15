"""Bank transfer and USDT QR generation, rendering, and wallet-image caching.

Bank QR data comes from Pay2S and includes the amount and reference.
USDT QR data contains only the receiving address; reuse its PNG until the wallet changes.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import io
import json
from functools import lru_cache
from threading import Lock

import aiohttp
import qrcode
from PIL import Image, ImageDraw, ImageFilter

from app.payments.usdt_bep20 import valid_bep20_address

PAY2S_QR_URL = 'https://api.pay2s.vn/vietqr/generate'
MAX_QR_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_QR_IMAGE_PIXELS = 2_000_000
_qr_cache_lock = Lock()

__all__ = ['PaymentQRError', 'generate_bank_qr', 'generate_usdt_qr']


class PaymentQRError(ValueError):
    """Payment QR could not be generated; messages are safe to show to customers."""


def _encode_png(image: Image.Image) -> bytes:
    output = io.BytesIO()
    image.convert('RGB').save(output, format='PNG')
    return output.getvalue()


def _frame_qr(
    qr: Image.Image,
    *,
    outside: int = 32,
    padding: int = 16,
    background: str = '#eff7ff',
    outline: str = '#c2ddff',
) -> bytes:
    """Frame an unscaled QR, preserving its modules and quiet zone."""
    width, height = qr.width + 2 * (outside + padding), qr.height + 2 * (outside + padding)
    bounds = (outside, outside, width - outside - 1, height - outside - 1)
    card = Image.new('RGBA', (width, height), background)
    shadow = Image.new('RGBA', card.size)
    ImageDraw.Draw(shadow).rounded_rectangle(
        (bounds[0], bounds[1] + 8, bounds[2], bounds[3] + 8), radius=26, fill=(68, 124, 181, 35)
    )
    card.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(12)))
    ImageDraw.Draw(card).rounded_rectangle(
        bounds, radius=26, fill='white', outline=outline, width=2
    )
    card.paste(qr, (outside + padding, outside + padding))
    return _encode_png(card)


def extract_qr_image(result: object) -> bytes:
    """Validate the Pay2S response and decode its bounded PNG payload."""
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
        return _frame_qr(qr)
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        if isinstance(exc, PaymentQRError):
            raise
        raise PaymentQRError('Pay2S trả về ảnh QR không hợp lệ. Vui lòng thử lại.') from exc


async def generate_bank_qr(
    account: str, owner: str, bank_code: str, amount: int, reference: str
) -> bytes:
    """Fetch and frame a VietQR containing this transfer's amount and reference."""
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


def render_usdt_qr_png(wallet_address: str) -> bytes:
    """Encode a validated wallet address with a quiet zone and a small USDT badge."""
    address = wallet_address.strip()
    if not valid_bep20_address(address):
        raise PaymentQRError('Địa chỉ ví BEP-20 không hợp lệ để tạo mã QR.')
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_H, box_size=10, border=4)
    qr.add_data(address, optimize=0)
    qr.make(fit=True)
    image = qr.make_image(fill_color=(18, 20, 23), back_color='white').convert('RGBA')
    _draw_usdt_center_badge(image, image.width // 2, image.height // 2, diameter=68)
    return _frame_qr(image, outside=24, padding=0, background='#f6f8fa', outline='#e8e0c8')


@lru_cache(maxsize=1)
def _cached_usdt_qr(wallet_address: str) -> bytes:
    return render_usdt_qr_png(wallet_address)


def _get_usdt_qr(wallet_address: str) -> bytes:
    # lru_cache alone can render several times on simultaneous cache misses.
    # Hold the lock in a worker thread so rendering never blocks the event loop.
    with _qr_cache_lock:
        return _cached_usdt_qr(wallet_address)


async def generate_usdt_qr(wallet_address: str) -> bytes:
    """Reuse the current wallet's PNG until its address changes (per process)."""
    return await asyncio.to_thread(_get_usdt_qr, wallet_address.strip())


def _draw_usdt_center_badge(
    canvas: Image.Image, center_x: int, center_y: int, diameter: int
) -> None:
    """Draw a high-resolution anti-aliased Tether USDT badge centered at (center_x, center_y)."""
    scale = 4
    badge_size = diameter * scale
    badge = Image.new('RGBA', (badge_size, badge_size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(badge)

    # Outer white ring
    draw.ellipse((0, 0, badge_size - 1, badge_size - 1), fill=(255, 255, 255, 255))

    # Inner teal circle (#0e9384)
    ring = max(8, int(badge_size * 0.075))
    draw.ellipse(
        (ring, ring, badge_size - 1 - ring, badge_size - 1 - ring),
        fill=(14, 147, 132, 255),
    )

    # White diamond / shield polygon inside the teal circle
    cx = badge_size / 2
    cy = badge_size / 2
    r = badge_size / 2 - ring
    diamond = [
        (cx - r * 0.46, cy - r * 0.44),
        (cx + r * 0.46, cy - r * 0.44),
        (cx + r * 0.68, cy - r * 0.08),
        (cx, cy + r * 0.64),
        (cx - r * 0.68, cy - r * 0.08),
    ]
    draw.polygon(diamond, fill=(255, 255, 255, 255))

    # Teal Tether 'T' + horizontal oval inside the white diamond
    teal = (14, 147, 132, 255)
    bar_w = r * 0.62
    bar_h = max(4, r * 0.13)
    top_y = cy - r * 0.28
    # Top horizontal bar of T
    draw.rounded_rectangle(
        (cx - bar_w / 2, top_y, cx + bar_w / 2, top_y + bar_h),
        radius=bar_h / 2,
        fill=teal,
    )
    # Vertical stem of T
    stem_w = max(4, r * 0.14)
    draw.rounded_rectangle(
        (cx - stem_w / 2, top_y, cx + stem_w / 2, cy + r * 0.28),
        radius=stem_w / 2,
        fill=teal,
    )
    # Horizontal ellipse ring around the stem
    oval_w = r * 0.72
    oval_h = r * 0.22
    oval_cy = cy - r * 0.02
    stroke = max(3, int(r * 0.085))
    draw.ellipse(
        (cx - oval_w / 2, oval_cy - oval_h / 2, cx + oval_w / 2, oval_cy + oval_h / 2),
        outline=teal,
        width=stroke,
    )

    badge_small = badge.resize((diameter, diameter), Image.Resampling.LANCZOS)
    canvas.alpha_composite(
        badge_small, (int(center_x - diameter // 2), int(center_y - diameter // 2))
    )
