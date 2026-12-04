"""Development supervisor for the combined bot/API and the standalone API."""

import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from threading import Event

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]
CHILD_ENV = 'SELLER_BOT_RELOAD_CHILD'
logger = logging.getLogger(__name__)


def reload_enabled(root: Path = ROOT) -> bool:
    values = dotenv_values(root / '.env')
    environment = os.environ.get('APP_ENV', values.get('APP_ENV') or 'development').strip().lower()
    enabled = os.environ.get('DEV_RELOAD', values.get('DEV_RELOAD') or 'true').strip().lower()
    return (
        environment in ('dev', 'developer', 'development')
        and enabled == 'true'
        and os.environ.get(CHILD_ENV) != '1'
    )


def source_snapshot(root: Path) -> dict[str, tuple[int, int]]:
    paths = [root / 'bot.py', root / 'api.py', root / '.env']
    for directory, children, files in os.walk(root / 'app'):
        children[:] = [name for name in children if name not in ('web', '__pycache__')]
        paths.extend(Path(directory) / name for name in files if name.endswith('.py'))
    snapshot = {}
    for path in paths:
        try:
            info = path.stat()
            snapshot[str(path)] = (info.st_mtime_ns, info.st_size)
        except FileNotFoundError:
            continue
    return snapshot


def stop_child(child: subprocess.Popen):
    if child.poll() is not None:
        return
    try:
        child.send_signal(signal.CTRL_BREAK_EVENT if os.name == 'nt' else signal.SIGINT)
        child.wait(timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def supervise(
    script: Path, root: Path = ROOT, interval: float = 0.5, stop_event: Event | None = None
):
    environment = os.environ.copy()
    environment[CHILD_ENV] = '1'

    def start():
        logger.info('Starting development process: %s', script.name)
        return subprocess.Popen(
            [sys.executable, '-B', str(script)],
            cwd=root,
            env=environment,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == 'nt' else 0,
        )

    snapshot = source_snapshot(root)
    child = start()
    try:
        while stop_event is None or not stop_event.is_set():
            time.sleep(interval)
            current = source_snapshot(root)
            if current != snapshot:
                # Let a group of file writes settle before replacing the process.
                time.sleep(0.3)
                snapshot = source_snapshot(root)
                logger.info('Source changed; reloading %s', script.name)
                stop_child(child)
                child = start()
    except KeyboardInterrupt:
        pass
    finally:
        stop_child(child)


def run_entrypoint(mode: str):
    if reload_enabled():
        logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
        supervise(ROOT / ('bot.py' if mode == 'bot' else 'api.py'))
        return
    if os.name == 'nt' and os.environ.get(CHILD_ENV) == '1':
        signal.signal(signal.SIGBREAK, signal.default_int_handler)
    from app.core.runtime import run_api, run_bot

    (run_bot if mode == 'bot' else run_api)()
