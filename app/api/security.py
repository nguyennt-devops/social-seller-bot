"""Lightweight sliding-window rate limiter and HTTP security headers."""

from __future__ import annotations

import math
import time
from collections import deque
from ipaddress import ip_address

from fastapi import Request, Response

APP_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)
DOCS_PATHS = frozenset({'/docs', '/docs/oauth2-redirect', '/redoc'})

AUTH_VERIFY_LIMIT = (60, 60.0)
WEBHOOK_LIMIT = (120, 60.0)
API_LIMIT = (100, 1.0)


def _is_loopback(host: str) -> bool:
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return host == 'localhost'


def client_ip(request: Request) -> str:
    """Resolve the caller IP, trusting proxy headers only from local reverse proxies."""
    peer = request.client.host if request.client and request.client.host else ''
    if not peer or _is_loopback(peer):
        cf_ip = request.headers.get('cf-connecting-ip', '').strip()
        if cf_ip:
            return cf_ip
        forwarded = request.headers.get('x-forwarded-for', '')
        if forwarded:
            first = forwarded.split(',', 1)[0].strip()
            if first:
                return first
    return peer or 'unknown'


class RateLimiter:
    """Memory-bounded in-process sliding-window rate limiter."""

    def __init__(self, max_entries: int = 4096):
        self.max_entries = max_entries
        self._buckets: dict[tuple[str, str], deque[float]] = {}

    def check(self, bucket: str, key: str, limit: int, window_seconds: float) -> int | None:
        now = time.monotonic()
        cutoff = now - window_seconds
        composite = (bucket, key)
        timestamps = self._buckets.get(composite)
        if timestamps is not None:
            while timestamps and timestamps[0] <= cutoff:
                timestamps.popleft()
            if not timestamps:
                self._buckets.pop(composite, None)
                timestamps = None
        if timestamps is None:
            if len(self._buckets) >= self.max_entries:
                self._evict_oldest(now, window_seconds)
            timestamps = deque()
            self._buckets[composite] = timestamps
        if len(timestamps) >= limit:
            retry_after = max(1, math.ceil(timestamps[0] + window_seconds - now))
            return retry_after
        timestamps.append(now)
        return None

    def _evict_oldest(self, now: float, window_seconds: float) -> None:
        cutoff = now - window_seconds
        stale = [key for key, values in self._buckets.items() if not values or values[-1] <= cutoff]
        for key in stale:
            self._buckets.pop(key, None)
        if len(self._buckets) >= self.max_entries:
            oldest = min(self._buckets, key=lambda key: self._buckets[key][-1])
            self._buckets.pop(oldest, None)


def rate_limit_rule(method: str, path: str) -> tuple[str, int, float] | None:
    if path == '/api/admin/auth/verify' and method == 'POST':
        return ('auth_verify', *AUTH_VERIFY_LIMIT)
    if path == '/api/webhooks/pay2s' and method == 'POST':
        return ('pay2s_webhook', *WEBHOOK_LIMIT)
    if path.startswith('/api/'):
        return ('api', *API_LIMIT)
    return None


def apply_security_headers(request: Request, response: Response, *, is_production: bool) -> None:
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Permissions-Policy'] = 'camera=(), microphone=(), geolocation=()'
    if request.url.path not in DOCS_PATHS:
        response.headers['Content-Security-Policy'] = APP_CSP
    if is_production:
        response.headers['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'
