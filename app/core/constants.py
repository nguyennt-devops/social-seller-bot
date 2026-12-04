"""Business limits and shared presentation settings."""

from datetime import timedelta, timezone

LOCAL_TZ = timezone(timedelta(hours=7))
MIN_TOPUP = 10_000
MAX_TOPUP = 10_000_000
TOPUP_TTL_SECONDS = 5 * 60
USDT_TOPUP_GRACE_SECONDS = 10 * 60
QUOTE_TTL_SECONDS = 10 * 60
API_MAX_QUANTITY = 100
BOT_MAX_QUANTITY = 20_000
ORDER_BATCH_SIZE = 500
PAGE_SIZE = 8
TOPUP_AMOUNTS = (10_000, 50_000, 100_000, 200_000, 500_000)
