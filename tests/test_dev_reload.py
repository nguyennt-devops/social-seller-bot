import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app.core.dev_reloader import CHILD_ENV, reload_enabled, source_snapshot, stop_child, supervise


class DevReloadTests(unittest.TestCase):
    def test_reloader_only_runs_for_development_parent(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {}, clear=True):
            root = Path(temp)
            (root / '.env').write_text(
                'APP_ENV=development\nBOT_TOKEN=not-exported', encoding='utf-8'
            )
            self.assertTrue(reload_enabled(root))
            self.assertNotIn('BOT_TOKEN', os.environ)
            with patch.dict(os.environ, {CHILD_ENV: '1'}):
                self.assertFalse(reload_enabled(root))
            with patch.dict(os.environ, {'APP_ENV': 'production'}):
                self.assertFalse(reload_enabled(root))
            with patch.dict(os.environ, {'DEV_RELOAD': 'false'}):
                self.assertFalse(reload_enabled(root))

    def test_snapshot_watches_python_and_env_but_excludes_frontend_and_runtime_data(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'app' / 'web').mkdir(parents=True)
            (root / 'app' / 'module.py').write_text('value=1')
            (root / 'bot.py').write_text('pass')
            (root / '.env').write_text('APP_ENV=development')
            original = source_snapshot(root)
            (root / 'app' / 'web' / 'ignored.py').write_text('ignored')
            (root / 'shop.db').write_text('ignored')
            self.assertEqual(original, source_snapshot(root))
            (root / 'app' / 'module.py').write_text('value=2000')
            self.assertNotEqual(original, source_snapshot(root))

    def test_supervisor_stops_old_process_before_starting_replacement(self):
        first, second = Mock(), Mock()
        events = []

        def start(*args, **kwargs):
            events.append('start')
            self.assertEqual(kwargs['env'][CHILD_ENV], '1')
            return first if events.count('start') == 1 else second

        def stop(process):
            events.append('stop-first' if process is first else 'stop-second')

        with (
            patch(
                'app.core.dev_reloader.source_snapshot',
                side_effect=[{}, {'changed': (1, 1)}, {'changed': (1, 1)}],
            ),
            patch('app.core.dev_reloader.subprocess.Popen', side_effect=start),
            patch('app.core.dev_reloader.stop_child', side_effect=stop),
            patch('app.core.dev_reloader.time.sleep', side_effect=[None, None, KeyboardInterrupt]),
        ):
            supervise(Path('bot.py'))
        self.assertEqual(events, ['start', 'stop-first', 'start', 'stop-second'])

    def test_stop_waits_for_process_exit(self):
        child = Mock()
        child.poll.return_value = None
        stop_child(child)
        child.send_signal.assert_called_once()
        child.wait.assert_called_once_with(timeout=20)
        child.kill.assert_not_called()

    def test_real_child_reloads_changed_env_and_shuts_down(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            script = root / 'bot.py'
            script.write_text(
                """import json, os, signal, time
from pathlib import Path
from dotenv import dotenv_values
root = Path(__file__).parent
if os.name == 'nt':
    signal.signal(signal.SIGBREAK, signal.default_int_handler)
with (root / 'runs.jsonl').open('a') as stream:
    stream.write(json.dumps({'pid': os.getpid(), 'value': dotenv_values(root / '.env')['VALUE']}) + '\\n')
try:
    while True: time.sleep(.05)
except KeyboardInterrupt: pass
finally:
    with (root / 'stopped.jsonl').open('a') as stream: stream.write(str(os.getpid()) + '\\n')
""",
                encoding='utf-8',
            )
            (root / '.env').write_text('VALUE=first', encoding='utf-8')
            stop = threading.Event()
            worker = threading.Thread(target=supervise, args=(script, root, 0.05, stop))
            worker.start()

            def wait_runs(count):
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline:
                    try:
                        rows = [
                            json.loads(line)
                            for line in (root / 'runs.jsonl').read_text().splitlines()
                        ]
                        if len(rows) >= count:
                            return rows
                    except (FileNotFoundError, json.JSONDecodeError):
                        pass
                    time.sleep(0.05)
                self.fail('Development process did not start/reload')

            try:
                first = wait_runs(1)[0]
                (root / '.env').write_text('VALUE=second', encoding='utf-8')
                runs = wait_runs(2)
                self.assertEqual([row['value'] for row in runs], ['first', 'second'])
                self.assertNotEqual(first['pid'], runs[1]['pid'])
            finally:
                stop.set()
                worker.join(timeout=30)
            self.assertFalse(worker.is_alive())
            self.assertEqual(
                (root / 'stopped.jsonl').read_text().splitlines(), [str(row['pid']) for row in runs]
            )
