import hashlib
import io
import os
import signal
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import start_pikamc as launcher
from app.core.config import Config


class PikamcLauncherTests(unittest.TestCase):
    def config(self):
        return Config(
            bot_token='123456:TEST',
            admin_ids=frozenset({999}),
            application_environment='production',
            api_base_url='https://api.example.com',
            platform_port=25010,
        )

    def test_official_download_is_verified_cached_and_repaired_if_modified(self):
        payload = b'fixture-executable-not-run'
        with (
            tempfile.TemporaryDirectory() as temp,
            patch('start_pikamc.platform.system', return_value='Linux'),
            patch('start_pikamc.platform.machine', return_value='x86_64'),
            patch.dict(launcher.DIGESTS, {'amd64': hashlib.sha256(payload).hexdigest()}),
            patch('start_pikamc.urllib.request.urlopen') as download,
        ):
            download.return_value = io.BytesIO(payload)
            binary = launcher.cloudflared_binary(temp)
            self.assertEqual(binary.read_bytes(), payload)
            self.assertTrue(
                download.call_args.args[0].startswith(
                    'https://github.com/cloudflare/cloudflared/releases/download/'
                )
            )
            download.reset_mock()
            self.assertEqual(launcher.cloudflared_binary(temp), binary)
            download.assert_not_called()
            binary.write_bytes(b'modified')
            download.return_value = io.BytesIO(payload)
            self.assertEqual(launcher.cloudflared_binary(temp).read_bytes(), payload)

    def test_invalid_download_is_not_installed_and_temporary_files_are_removed(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch('start_pikamc.platform.system', return_value='Linux'),
            patch('start_pikamc.platform.machine', return_value='x86_64'),
            patch('start_pikamc.urllib.request.urlopen', return_value=io.BytesIO(b'invalid')),
        ):
            with self.assertRaisesRegex(ValueError, 'Checksum'):
                launcher.cloudflared_binary(temp)
            self.assertEqual([path for path in Path(temp).rglob('*') if path.is_file()], [])

    def test_api_readiness_uses_public_host_header_and_local_platform_port(self):
        process = MagicMock()
        process.poll.return_value = None
        connection = MagicMock()
        connection.getresponse.return_value.status = 200
        connection.getresponse.return_value.read.return_value = b'{"status":"ok"}'
        with patch('start_pikamc.http.client.HTTPConnection', return_value=connection) as connect:
            self.assertTrue(launcher.wait_for_api(process, self.config(), threading.Event()))
        connect.assert_called_once_with('127.0.0.1', 25010, timeout=1)
        connection.request.assert_called_once_with(
            'GET', '/health', headers={'Host': 'api.example.com'}
        )
        connection.close.assert_called_once()

    def test_tunnel_failure_stops_bot_and_token_never_enters_command_line(self):
        bot = MagicMock(pid=12345)
        bot.poll.return_value = None
        tunnel = MagicMock(pid=12346)
        tunnel.poll.return_value = 7
        stopped = MagicMock()
        stopped.wait.return_value = False
        with (
            patch('start_pikamc.threading.Event', return_value=stopped),
            patch('start_pikamc.signal.signal'),
            patch('start_pikamc.wait_for_api', return_value=True),
            patch('start_pikamc.subprocess.Popen', side_effect=[bot, tunnel]) as spawn,
            patch('start_pikamc.os.killpg', create=True) as kill,
            patch.dict(os.environ, {'BOT_TOKEN': 'private-bot-token'}, clear=True),
        ):
            self.assertEqual(
                launcher.supervise(self.config(), Path('/tmp/cloudflared'), 'private-tunnel-token'),
                7,
            )
        argv = spawn.call_args_list[1].args[0]
        self.assertNotIn('private-tunnel-token', ' '.join(argv))
        self.assertIn('--protocol', argv)
        self.assertEqual(argv[argv.index('--protocol') + 1], 'http2')
        environment = spawn.call_args_list[1].kwargs['env']
        self.assertEqual(environment['TUNNEL_TOKEN'], 'private-tunnel-token')
        self.assertEqual(environment['TUNNEL_TRANSPORT_PROTOCOL'], 'http2')
        self.assertNotIn('BOT_TOKEN', environment)
        kill.assert_called_once_with(bot.pid, signal.SIGINT)
        bot.wait.assert_called_once()

    def test_api_startup_failure_does_not_start_tunnel_or_leave_bot_running(self):
        bot = MagicMock(pid=12345)
        bot.poll.return_value = None
        with (
            patch('start_pikamc.signal.signal'),
            patch('start_pikamc.wait_for_api', side_effect=RuntimeError('API failed')),
            patch('start_pikamc.subprocess.Popen', return_value=bot) as spawn,
            patch('start_pikamc.os.killpg', create=True) as kill,
        ):
            with self.assertRaisesRegex(RuntimeError, 'API failed'):
                launcher.supervise(self.config(), Path('/tmp/cloudflared'), 'test-token')
        self.assertEqual(spawn.call_count, 1)
        kill.assert_called_once_with(bot.pid, signal.SIGINT)

    def test_stop_kills_a_child_that_does_not_exit_in_time(self):
        process = MagicMock(pid=12345)
        process.poll.return_value = None
        process.wait.side_effect = [subprocess.TimeoutExpired('child', 0), 0]
        forced_signal = 9
        with (
            patch('start_pikamc.os.killpg', create=True) as kill,
            patch('start_pikamc.signal.SIGKILL', forced_signal, create=True),
        ):
            launcher.stop_children([process], timeout=0)
        self.assertEqual(
            kill.call_args_list,
            [call(process.pid, signal.SIGINT), call(process.pid, forced_signal)],
        )

    def test_missing_tunnel_token_starts_no_process_and_reveals_no_credentials(self):
        with (
            patch('start_pikamc.load_config', return_value=self.config()),
            patch.dict(os.environ, {}, clear=True),
            patch('start_pikamc.cloudflared_binary') as binary,
            patch('start_pikamc.subprocess.Popen') as spawn,
            patch('start_pikamc.logging.basicConfig'),
            self.assertLogs('pikamc', level='ERROR'),
        ):
            self.assertEqual(launcher.main(), 1)
        binary.assert_not_called()
        spawn.assert_not_called()

    def test_windows_local_is_not_used_to_install_the_linux_connector(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch('start_pikamc.platform.system', return_value='Windows'),
            patch('start_pikamc.urllib.request.urlopen') as download,
        ):
            with self.assertRaisesRegex(ValueError, 'Linux/PIKAMC'):
                launcher.cloudflared_binary(temp)
        download.assert_not_called()

    def test_transport_defaults_to_http2_and_allows_explicit_override(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(launcher.transport_protocol(), 'http2')
        for protocol in ('http2', 'quic', 'auto'):
            with patch.dict(os.environ, {'TUNNEL_TRANSPORT_PROTOCOL': protocol}, clear=True):
                self.assertEqual(launcher.transport_protocol(), protocol)
        with patch.dict(os.environ, {'TUNNEL_TRANSPORT_PROTOCOL': 'invalid'}, clear=True):
            with self.assertRaises(ValueError):
                launcher.transport_protocol()
