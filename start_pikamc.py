"""Run the bot and a named Cloudflare Tunnel together on a Linux app panel."""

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
from contextlib import suppress
from pathlib import Path
from urllib.parse import urlsplit

from app.core.config import BASE_DIR, load_config

logger = logging.getLogger('pikamc')
VERSION = '2026.11.2'
# SHA-256 digests published on the official cloudflare/cloudflared release assets.
DIGESTS = {
    'amd64': '56f13335143ec0e22772963290683a84a04114a35ec64cbc794a4d39ff9bb8cf',
    'arm64': '04a7b7f08bce85d56b26ffe1fdbfbb21a074495a363d16f0783c40e25b5c5281',
}


def file_digest(path):
    digest = hashlib.sha256()
    with path.open('rb') as source:
        while chunk := source.read(64 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def cloudflared_binary(cache_root):
    if platform.system() != 'Linux':
        raise ValueError(
            'start_pikamc.py is for Linux/PIKAMC only. Use bot.py for local development.'
        )
    arch = {'x86_64': 'amd64', 'amd64': 'amd64', 'aarch64': 'arm64', 'arm64': 'arm64'}.get(
        platform.machine().lower()
    )
    if arch is None:
        raise ValueError('Unsupported server architecture for the cloudflared launcher.')
    directory = Path(cache_root) / VERSION / arch
    directory.mkdir(parents=True, exist_ok=True)
    binary = directory / 'cloudflared'
    if binary.is_file() and file_digest(binary) == DIGESTS[arch]:
        binary.chmod(0o700)
        return binary
    logger.info('Downloading official cloudflared %s (%s)...', VERSION, arch)
    url = f'https://github.com/cloudflare/cloudflared/releases/download/{VERSION}/cloudflared-linux-{arch}'
    temporary = None
    try:
        with (
            urllib.request.urlopen(url, timeout=60) as response,
            tempfile.NamedTemporaryFile(dir=directory, prefix='download-', delete=False) as output,
        ):
            temporary = Path(output.name)
            size = 0
            while chunk := response.read(64 * 1024):
                size += len(chunk)
                if size > 128 * 1024 * 1024:
                    raise ValueError(
                        'Downloaded cloudflared binary exceeds the maximum allowed size.'
                    )
                output.write(chunk)
        if file_digest(temporary) != DIGESTS[arch]:
            raise ValueError(
                'Checksum mismatch for downloaded cloudflared binary; aborting execution.'
            )
        temporary.chmod(0o700)
        temporary.replace(binary)
        return binary
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def wait_for_api(bot, configuration, stopped, timeout=60):
    deadline = time.monotonic() + timeout
    while not stopped.is_set() and time.monotonic() < deadline:
        if bot.poll() is not None:
            raise RuntimeError(
                'Bot exited before the local API became ready; check the logs above.'
            )
        connection = http.client.HTTPConnection('127.0.0.1', configuration.api_bind_port, timeout=1)
        try:
            connection.request(
                'GET', '/health', headers={'Host': urlsplit(configuration.api_base_url).hostname}
            )
            response = connection.getresponse()
            if response.status == 200 and json.loads(response.read(1024)).get('status') == 'ok':
                return True
        except (OSError, http.client.HTTPException, ValueError):
            pass
        finally:
            connection.close()
        stopped.wait(0.25)
    if stopped.is_set():
        return False
    raise RuntimeError('Local API did not become ready within 60 seconds; tunnel was not started.')


def stop_children(children, timeout=15):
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


def transport_protocol(value: str | None = None):
    if value is None:
        value = os.getenv('TUNNEL_TRANSPORT_PROTOCOL', 'http2')
    protocol = value.strip().lower()
    if protocol not in ('auto', 'http2', 'quic'):
        raise ValueError('TUNNEL_TRANSPORT_PROTOCOL must be auto, http2, or quic.')
    return protocol


def supervise(configuration, binary, token, protocol='http2'):
    stopped = threading.Event()
    children = []
    old_handlers = {}
    for name in (signal.SIGINT, signal.SIGTERM):
        old_handlers[name] = signal.signal(name, lambda *_: stopped.set())
    try:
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
        if not wait_for_api(bot, configuration, stopped):
            return 0
        allowed = (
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
        tunnel_env = {name: os.environ[name] for name in allowed if name in os.environ}
        tunnel_env['TUNNEL_TOKEN'] = token
        tunnel_env['TUNNEL_TRANSPORT_PROTOCOL'] = protocol
        tunnel = subprocess.Popen(
            [str(binary), 'tunnel', '--no-autoupdate', '--protocol', protocol, 'run'],
            cwd=BASE_DIR,
            env=tunnel_env,
            start_new_session=True,
        )
        children.append(tunnel)
        logger.info(
            'Local API is ready. Starting Cloudflare Tunnel (%s) for %s',
            protocol,
            configuration.api_base_url,
        )
        while not stopped.wait(0.5):
            for name, process in (('bot', bot), ('cloudflared', tunnel)):
                code = process.poll()
                if code is not None:
                    logger.error('%s stopped (exit %s); stopping both processes.', name, code)
                    return code or 1
        return 0
    finally:
        try:
            stop_children(children)
        finally:
            for name, handler in old_handlers.items():
                signal.signal(name, handler)


def main():
    logging.basicConfig(level=logging.INFO, format='[PIKAMC] %(message)s')
    try:
        configuration = load_config()
        if not configuration.is_production or not configuration.api_enabled:
            raise ValueError('Tunnel launcher requires APP_ENV=production and API_ENABLED=true.')
        token = os.getenv('CLOUDFLARE_TUNNEL_TOKEN', '').strip()
        if not token or any(character.isspace() for character in token):
            raise ValueError(
                'CLOUDFLARE_TUNNEL_TOKEN must be set to a valid token in .env without whitespace.'
            )
        protocol = transport_protocol(configuration.tunnel_transport_protocol)
        binary = cloudflared_binary(BASE_DIR / '.runtime' / 'cloudflared')
        return supervise(configuration, binary, token, protocol)
    except (OSError, ValueError, RuntimeError) as error:
        logger.error('%s', error)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
