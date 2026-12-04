"""Validate admin image uploads and prepare Telegram-compatible JPEG images."""

import base64
import binascii
import io
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError

from app.core.errors import ShopError

MAX_ANNOUNCEMENT_IMAGE_BYTES = 8 * 1024 * 1024


def normalize_announcement_image(data_url: str | None) -> bytes | None:
    if data_url is None:
        return None
    try:
        prefix, encoded = data_url.split(',', 1)
        if prefix not in (
            'data:image/jpeg;base64',
            'data:image/png;base64',
            'data:image/webp;base64',
        ):
            raise ValueError('Unsupported image type')
        content = base64.b64decode(encoded, validate=True)
        if not content or len(content) > MAX_ANNOUNCEMENT_IMAGE_BYTES:
            raise ValueError('Image too large')
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(content)) as original:
                if original.format not in ('JPEG', 'PNG', 'WEBP'):
                    raise ValueError('Unsupported image type')
                if original.width * original.height > 20_000_000:
                    raise ValueError('Too many pixels')
                if max(original.size) > min(original.size) * 20:
                    raise ValueError('Invalid aspect ratio')
                image = ImageOps.exif_transpose(original)
                image.thumbnail((2000, 2000))
                rgba = image.convert('RGBA')
                background = Image.new('RGBA', rgba.size, 'white')
                background.alpha_composite(rgba)
                output = io.BytesIO()
                background.convert('RGB').save(output, format='JPEG', quality=88)
                return output.getvalue()
    except (
        ValueError,
        OSError,
        binascii.Error,
        UnidentifiedImageError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as error:
        raise ShopError(
            'Ảnh phải là JPG, PNG hoặc WebP hợp lệ, tối đa 8 MB và 20 triệu điểm ảnh; '
            'tỉ lệ hai chiều không quá 20 lần.',
            'invalid_announcement_image',
            422,
        ) from error
