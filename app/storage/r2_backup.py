"""Periodic SQLite online backup compressed with gzip and uploaded to Cloudflare R2 (S3 SigV4)."""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import hmac
import logging
import sqlite3
import tempfile
import time
from collections.abc import AsyncIterator
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import quote, urlsplit

import aiohttp

from app.core.config import Config
from app.core.constants import LOCAL_TZ

if TYPE_CHECKING:
    from app.storage.database import Database

logger = logging.getLogger(__name__)

CHUNK_SIZE = 256 * 1024
UPLOAD_TIMEOUT_SECONDS = 180.0
DEFAULT_INITIAL_DELAY_SECONDS = 30.0
RETRY_DELAY_SECONDS = 900.0
R2_LAST_BACKUP_AT_KEY = 'r2_last_backup_at'


def _hmac_sha256(key: bytes, message: str) -> bytes:
    return hmac.new(key, message.encode('utf-8'), hashlib.sha256).digest()


def build_r2_endpoint(account_id: str, endpoint_url: str = '') -> str:
    custom = endpoint_url.strip().rstrip('/')
    if custom:
        return custom
    return f'https://{account_id.strip()}.r2.cloudflarestorage.com'


def sign_s3_put_headers(
    *,
    host: str,
    canonical_uri: str,
    access_key_id: str,
    secret_access_key: str,
    payload_sha256: str,
    content_length: int,
    content_type: str = 'application/gzip',
    now: datetime | None = None,
    region: str = 'auto',
    service: str = 's3',
) -> dict[str, str]:
    """Return AWS Signature Version 4 headers for an S3/R2 PUT Object request."""
    timestamp = (now or datetime.now(UTC)).astimezone(UTC)
    amz_date = timestamp.strftime('%Y%m%dT%H%M%SZ')
    date_stamp = timestamp.strftime('%Y%m%d')

    canonical_headers = (
        f'content-type:{content_type}\n'
        f'host:{host}\n'
        f'x-amz-content-sha256:{payload_sha256}\n'
        f'x-amz-date:{amz_date}\n'
    )
    signed_headers = 'content-type;host;x-amz-content-sha256;x-amz-date'
    canonical_request = '\n'.join(
        (
            'PUT',
            canonical_uri,
            '',
            canonical_headers,
            signed_headers,
            payload_sha256,
        )
    )
    credential_scope = f'{date_stamp}/{region}/{service}/aws4_request'
    string_to_sign = '\n'.join(
        (
            'AWS4-HMAC-SHA256',
            amz_date,
            credential_scope,
            hashlib.sha256(canonical_request.encode('utf-8')).hexdigest(),
        )
    )

    k_date = _hmac_sha256(f'AWS4{secret_access_key}'.encode('utf-8'), date_stamp)
    k_region = _hmac_sha256(k_date, region)
    k_service = _hmac_sha256(k_region, service)
    k_signing = _hmac_sha256(k_service, 'aws4_request')
    signature = hmac.new(k_signing, string_to_sign.encode('utf-8'), hashlib.sha256).hexdigest()

    authorization = (
        f'AWS4-HMAC-SHA256 Credential={access_key_id}/{credential_scope}, '
        f'SignedHeaders={signed_headers}, Signature={signature}'
    )
    return {
        'Host': host,
        'Content-Type': content_type,
        'Content-Length': str(content_length),
        'x-amz-content-sha256': payload_sha256,
        'x-amz-date': amz_date,
        'Authorization': authorization,
    }


def create_sqlite_backup_gz(source_db: Path, destination_gz: Path) -> tuple[int, str]:
    """Create a WAL-safe SQLite snapshot, verify integrity, and write a gzip archive."""
    if not source_db.exists():
        raise FileNotFoundError(f'Database file not found: {source_db}')
    temp_snapshot = destination_gz.with_suffix('.tmp.db')
    try:
        src = sqlite3.connect(str(source_db), timeout=30.0)
        dst = sqlite3.connect(str(temp_snapshot))
        try:
            src.backup(dst, pages=200, sleep=0.02)
            check = dst.execute('PRAGMA quick_check(1)').fetchone()
            if check != ('ok',):
                raise RuntimeError(f'SQLite backup integrity check failed: {check!r}')
        finally:
            dst.close()
            src.close()

        hasher = hashlib.sha256()
        with (
            temp_snapshot.open('rb') as raw_in,
            destination_gz.open('wb') as raw_out,
        ):
            with gzip.GzipFile(
                filename=source_db.name,
                mode='wb',
                fileobj=raw_out,
                compresslevel=6,
                mtime=0,
            ) as gz:
                while chunk := raw_in.read(CHUNK_SIZE):
                    gz.write(chunk)

        size_bytes = destination_gz.stat().st_size
        with destination_gz.open('rb') as gz_in:
            while chunk := gz_in.read(CHUNK_SIZE):
                hasher.update(chunk)
        return size_bytes, hasher.hexdigest()
    finally:
        temp_snapshot.unlink(missing_ok=True)


async def _stream_file(path: Path) -> AsyncIterator[bytes]:
    with path.open('rb') as handle:
        while chunk := handle.read(CHUNK_SIZE):
            yield chunk


async def upload_backup_to_r2(
    *,
    file_path: Path,
    object_key: str,
    size_bytes: int,
    sha256_hex: str,
    account_id: str,
    bucket: str,
    access_key_id: str,
    secret_access_key: str,
    endpoint_url: str = '',
    session: aiohttp.ClientSession | None = None,
) -> str:
    """Upload a local gzipped backup file to Cloudflare R2 and return the uploaded object key."""
    base = build_r2_endpoint(account_id, endpoint_url)
    host = urlsplit(base).netloc
    clean_bucket = bucket.strip().strip('/')
    clean_key = object_key.lstrip('/')
    encoded_bucket = quote(clean_bucket, safe='')
    encoded_key = '/'.join(quote(part, safe='-_.~') for part in clean_key.split('/'))
    canonical_uri = f'/{encoded_bucket}/{encoded_key}'
    url = f'{base}{canonical_uri}'

    headers = sign_s3_put_headers(
        host=host,
        canonical_uri=canonical_uri,
        access_key_id=access_key_id.strip(),
        secret_access_key=secret_access_key.strip(),
        payload_sha256=sha256_hex,
        content_length=size_bytes,
    )

    owns_session = session is None
    http = session or aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=UPLOAD_TIMEOUT_SECONDS)
    )
    try:
        async with http.put(url, headers=headers, data=_stream_file(file_path)) as response:
            if response.status not in (200, 201, 204):
                detail = (await response.text()).strip()[:300]
                raise RuntimeError(f'R2 upload rejected with HTTP {response.status}: {detail}')
            return clean_key
    finally:
        if owns_session:
            await http.close()


class R2BackupWatcher:
    """Periodically snapshots SQLite and uploads compressed backups to Cloudflare R2."""

    def __init__(
        self,
        configuration: Config,
        *,
        database: Database | None = None,
        initial_delay: float = DEFAULT_INITIAL_DELAY_SECONDS,
    ) -> None:
        self.configuration = configuration
        self.database = database
        self.initial_delay = max(0.0, float(initial_delay))
        self.interval_seconds = max(3600, int(configuration.r2_backup_interval_hours) * 3600)
        self._task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()

    @property
    def enabled(self) -> bool:
        return bool(self.configuration.r2_backup_enabled)

    async def start(self) -> None:
        if not self.enabled or (self._task is not None and not self._task.done()):
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._loop(), name='r2-db-backup')
        logger.info(
            'R2 backup watcher started (bucket=%s, interval=%dh)',
            self.configuration.r2_bucket,
            self.configuration.r2_backup_interval_hours,
        )

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is None:
            return
        self._task.cancel()
        with suppress(asyncio.CancelledError):
            await self._task
        self._task = None

    async def _sleep(self, seconds: float) -> bool:
        if seconds <= 0:
            return not self._stop_event.is_set()
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=seconds)
            return False
        except asyncio.TimeoutError:
            return True

    async def next_delay_seconds(self, *, now: float | None = None) -> float:
        """Return seconds to wait before the next backup, resuming across restarts."""
        if self.database is None:
            return self.initial_delay
        try:
            raw = (await self.database.get_settings()).get(R2_LAST_BACKUP_AT_KEY, '')
            last_at = int(raw) if raw else 0
        except (ValueError, TypeError):
            last_at = 0
        if last_at <= 0:
            return self.initial_delay
        current = time.time() if now is None else now
        elapsed = max(0.0, current - last_at)
        remaining = self.interval_seconds - elapsed
        return max(self.initial_delay, remaining)

    async def _loop(self) -> None:
        first_delay = await self.next_delay_seconds()
        if first_delay > self.initial_delay:
            logger.info('Next R2 database backup scheduled in %ds', int(first_delay))
        if not await self._sleep(first_delay):
            return
        while not self._stop_event.is_set():
            try:
                await self.run_once()
                wait_seconds = float(self.interval_seconds)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception('Scheduled R2 database backup failed')
                wait_seconds = min(RETRY_DELAY_SECONDS, float(self.interval_seconds))
            if not await self._sleep(wait_seconds):
                return

    async def run_once(self, *, session: aiohttp.ClientSession | None = None) -> dict[str, object]:
        db_path = Path(self.configuration.database_path)
        stamp = datetime.now(LOCAL_TZ).strftime('%Y%m%d-%H%M%S')
        prefix = self.configuration.r2_backup_prefix.strip().strip('/')
        filename = f'{db_path.stem}-{stamp}.db.gz'
        object_key = f'{prefix}/{filename}' if prefix else filename

        with tempfile.TemporaryDirectory(prefix='r2-backup-') as temp_dir:
            gz_path = Path(temp_dir) / filename
            size_bytes, sha256_hex = await asyncio.to_thread(
                create_sqlite_backup_gz, db_path, gz_path
            )
            uploaded_key = await upload_backup_to_r2(
                file_path=gz_path,
                object_key=object_key,
                size_bytes=size_bytes,
                sha256_hex=sha256_hex,
                account_id=self.configuration.r2_account_id,
                bucket=self.configuration.r2_bucket,
                access_key_id=self.configuration.r2_access_key_id,
                secret_access_key=self.configuration.r2_secret_access_key,
                endpoint_url=self.configuration.r2_endpoint_url,
                session=session,
            )

        if self.database is not None:
            await self.database.set_settings({R2_LAST_BACKUP_AT_KEY: str(int(time.time()))})

        logger.info(
            'R2 database backup uploaded: key=%s size=%d sha256=%s',
            uploaded_key,
            size_bytes,
            sha256_hex[:12],
        )
        return {
            'key': uploaded_key,
            'size_bytes': size_bytes,
            'sha256': sha256_hex,
        }
