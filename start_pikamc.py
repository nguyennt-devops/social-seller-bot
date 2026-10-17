"""Run the bot and a named Cloudflare Tunnel together on a Linux app panel."""

from __future__ import annotations

import hashlib
import http.client
import json
import logging
import os
import platform
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path
from typing import Final
from urllib.parse import urlsplit

from app.config import BASE_DIR, Config, load_config

log = logging.getLogger('pikamc')
VERSION: Final = '2026.10.1'
DOWNLOAD_CHUNK_SIZE: Final = 64 * 1024
MAX_DOWNLOAD_BYTES: Final = 128 * 1024 * 1024
API_STARTUP_TIMEOUT: Final = 60
API_REQUEST_TIMEOUT: Final = 1
DOWNLOAD_TIMEOUT: Final = 60
POLL_INTERVAL: Final = 0.5
SHUTDOWN_TIMEOUT: Final = 15
API_RETRY_INTERVAL: Final = 0.25
HEALTH_PATH: Final = '/health'
TUNNEL_ENVIRONMENT: Final = (
    'PATH',
    'HOME',
    'USER',
    'LANG',
    'LC_ALL',
    'SSL_CERT_FILE',
    'SSL_CERT_DIR',
    'HTTP_PROXY',
    'HTTPS_PROXY',
    'ALL_PROXY',
    'NO_PROXY',
    'TMPDIR',
)
# SHA-256 digests published on the official cloudflare/cloudflared release assets.
DIGESTS: Final = {
    'amd64': '3bfc539f45d2620c71debb7a86be0efa737ed5ccbad9eb85c787116900e5c586',
    'arm64': '2c65dfabf616c40efc7545d107d7a57ad5e21377e2964b7e88af19a238074a46',
}


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as source:
        while chunk := source.read(DOWNLOAD_CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def cloudflared_binary(cache_root: str | Path) -> Path:
    if platform.system() != 'Linux':
        raise ValueError('start_pikamc.py dành cho Linux/PIKAMC. Development dùng bot.py.')
    arch = {'x86_64': 'amd64', 'amd64': 'amd64', 'aarch64': 'arm64', 'arm64': 'arm64'}.get(
        platform.machine().lower()
    )
    if arch is None:
        raise ValueError('Kiến trúc máy chủ chưa được hỗ trợ bởi launcher.')
    directory = Path(cache_root) / VERSION / arch
    directory.mkdir(parents=True, exist_ok=True)
    binary = directory / 'cloudflared'
    if binary.is_file() and file_digest(binary) == DIGESTS[arch]:
        binary.chmod(0o700)
        return binary
    log.info('Downloading official cloudflared %s (%s)...', VERSION, arch)
    url = f'https://github.com/cloudflare/cloudflared/releases/download/{VERSION}/cloudflared-linux-{arch}'
    temporary = None
    try:
        with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT) as response:
            with tempfile.NamedTemporaryFile(
                dir=directory, prefix='download-', delete=False
            ) as output:
                temporary = Path(output.name)
                size = 0
                while chunk := response.read(DOWNLOAD_CHUNK_SIZE):
                    size += len(chunk)
                    if size > MAX_DOWNLOAD_BYTES:
                        raise ValueError('File cloudflared tải về vượt giới hạn cho phép.')
                    output.write(chunk)
        if file_digest(temporary) != DIGESTS[arch]:
            raise ValueError('Checksum cloudflared không khớp. Không chạy file tải về.')
        temporary.chmod(0o700)
        temporary.replace(binary)
        return binary
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def wait_for_api(
    bot: subprocess.Popen,
    cfg: Config,
    stopped: threading.Event,
    timeout: float = API_STARTUP_TIMEOUT,
) -> bool:
    public_host = urlsplit(cfg.api_base_url).hostname
    if not public_host:
        raise ValueError('API_BASE_URL phải chứa hostname hợp lệ.')
    deadline = time.monotonic() + timeout
    while not stopped.is_set() and time.monotonic() < deadline:
        if bot.poll() is not None:
            raise RuntimeError('Bot đã dừng trước khi API sẵn sàng; kiểm tra log phía trên.')
        connection = http.client.HTTPConnection(
            '127.0.0.1', cfg.api_bind_port, timeout=API_REQUEST_TIMEOUT
        )
        try:
            connection.request('GET', HEALTH_PATH, headers={'Host': public_host})
            response = connection.getresponse()
            if response.status == 200 and json.loads(response.read(1024)).get('status') == 'ok':
                return True
        except (OSError, http.client.HTTPException, ValueError):
            pass
        finally:
            connection.close()
        stopped.wait(min(API_RETRY_INTERVAL, max(0, deadline - time.monotonic())))
    if stopped.is_set():
        return False
    raise RuntimeError(f'API chưa sẵn sàng sau {timeout:g} giây. Tunnel chưa được khởi chạy.')


def stop_children(children: Sequence[subprocess.Popen], timeout: float = SHUTDOWN_TIMEOUT) -> None:
    for process in children:
        if process.poll() is None:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGINT)
    deadline = time.monotonic() + timeout
    for process in children:
        try:
            process.wait(timeout=max(0.01, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()


def transport_protocol() -> str:
    protocol = os.getenv('TUNNEL_TRANSPORT_PROTOCOL', 'http2').strip().lower()
    if protocol not in ('auto', 'http2', 'quic'):
        raise ValueError('TUNNEL_TRANSPORT_PROTOCOL chỉ nhận auto, http2 hoặc quic.')
    return protocol


def tunnel_environment(token: str, protocol: str) -> dict[str, str]:
    """Build a minimal environment for cloudflared without leaking bot secrets."""
    environment = {name: os.environ[name] for name in TUNNEL_ENVIRONMENT if name in os.environ}
    environment['TUNNEL_TOKEN'] = token
    environment['TUNNEL_TRANSPORT_PROTOCOL'] = protocol
    return environment


def supervise(cfg: Config, binary: Path, token: str, protocol: str = 'http2') -> int:
    stopped = threading.Event()
    children: list[subprocess.Popen] = []
    old_handlers = {}

    def request_stop(_signum, _frame) -> None:
        stopped.set()

    try:
        for name in (signal.SIGINT, signal.SIGTERM):
            old_handlers[name] = signal.signal(name, request_stop)
        bot_env = os.environ.copy()
        for name in ('CLOUDFLARE_TUNNEL_TOKEN', 'TUNNEL_TOKEN', 'TUNNEL_TOKEN_FILE'):
            bot_env.pop(name, None)
        bot = subprocess.Popen(
            [sys.executable, '-u', '-B', str(BASE_DIR / 'bot.py')],
            cwd=BASE_DIR,
            env=bot_env,
            start_new_session=True,
        )
        children.append(bot)
        if not wait_for_api(bot, cfg, stopped):
            return 0
        tunnel = subprocess.Popen(
            [str(binary), 'tunnel', '--no-autoupdate', '--protocol', protocol, 'run'],
            cwd=BASE_DIR,
            env=tunnel_environment(token, protocol),
            start_new_session=True,
        )
        children.append(tunnel)
        log.info(
            'Local API is ready. Starting Cloudflare Tunnel (%s) for %s', protocol, cfg.api_base_url
        )
        while not stopped.wait(POLL_INTERVAL):
            for name, process in (('bot', bot), ('cloudflared', tunnel)):
                code = process.poll()
                if code is not None:
                    log.error('%s stopped (exit %s); stopping both processes.', name, code)
                    return code or 1
        return 0
    finally:
        try:
            stop_children(children)
        finally:
            for name, handler in old_handlers.items():
                signal.signal(name, handler)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format='[PIKAMC] %(message)s')
    try:
        cfg = load_config()
        if not cfg.is_production:
            raise ValueError('Launcher tunnel cần APP_ENV=production.')
        token = cfg.cloudflare_tunnel_token.strip()
        if not token or any(character.isspace() for character in token):
            raise ValueError('Chưa có CLOUDFLARE_TUNNEL_TOKEN trong settings của database.')
        protocol = transport_protocol()
        binary = cloudflared_binary(BASE_DIR / '.runtime' / 'cloudflared')
        return supervise(cfg, binary, token, protocol)
    except (OSError, ValueError, RuntimeError) as exc:
        log.error('%s', exc)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
