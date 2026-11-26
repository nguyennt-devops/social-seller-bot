"""Create a live SQLite backup on the host and pull it into a new local directory."""

import argparse
import filecmp
import shutil
import sqlite3
import subprocess
from contextlib import closing
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

SFTP_HOST = 'meteor.pikamc.vn'
SFTP_PORT = 2023
BACKUP_PATH = Path('backups/local-sync/shopmail.db')


def read_only_database(path: Path):
    return closing(sqlite3.connect(path.resolve(strict=True).as_uri() + '?mode=ro', uri=True))


def verify_database(connection: sqlite3.Connection):
    if connection.execute('PRAGMA quick_check(1)').fetchone() != ('ok',):
        raise ValueError('SQLite integrity check failed.')
    connection.execute('SELECT key FROM settings LIMIT 1').fetchone()


def snapshot(source: Path) -> Path:
    destination = BACKUP_PATH.resolve()
    source = source.resolve(strict=True)
    if source == destination:
        raise ValueError('The source must be the live database specified by DB_PATH.')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as temporary:
        staged = Path(temporary) / destination.name
        with read_only_database(source) as live, closing(sqlite3.connect(staged)) as copy:
            live.backup(copy)
            copy.execute('PRAGMA journal_mode=DELETE').fetchone()
            verify_database(copy)
        staged.chmod(0o600)
        staged.replace(destination)
    return destination


def download_live(sftp: list[str], remote: str, staged: Path):
    database = '/shopmail.db'
    metadata_commands = f'ls -1 /\nls -ln {database}\n'

    def metadata(output: str) -> str:
        lines = output.splitlines()
        for suffix in ('-wal', '-journal'):
            if database + suffix in lines:
                raise ValueError(
                    'SQLite has an active journal. Pull a server-side snapshot instead.'
                )
        for line in lines:
            if line.startswith('-') and line.endswith(f' {database}'):
                return line
        raise ValueError('Could not verify the production database metadata.')

    command = [*sftp, '-b', '-', '--', remote]
    first = subprocess.run(
        command,
        cwd=staged,
        input=metadata_commands + f'get {database} shopmail.db\n',
        capture_output=True,
        text=True,
        check=True,
    )
    before = metadata(first.stdout)
    second = subprocess.run(
        command,
        cwd=staged,
        input=f'get {database} comparison.db\n' + metadata_commands,
        capture_output=True,
        text=True,
        check=True,
    )
    comparison = staged / 'comparison.db'
    if before != metadata(second.stdout) or not filecmp.cmp(
        staged / 'shopmail.db', comparison, shallow=False
    ):
        raise ValueError(
            'Production changed during the SFTP transfer. Try again or pull a server-side snapshot.'
        )
    comparison.unlink()


def pull(username: str, key_file: Path, *, live: bool = False) -> Path:
    key_file = key_file.resolve(strict=True)
    local_root = Path('.runtime/dev-snapshots').resolve()
    local_root.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    destination = local_root / f'{timestamp}-{uuid4().hex[:8]}'
    sftp = ['sftp', '-P', str(SFTP_PORT), '-o', 'ConnectTimeout=10']
    pinned_hosts = Path('.runtime/pikamc-known-hosts').resolve()
    if pinned_hosts.is_file():
        sftp.extend(['-o', f'UserKnownHostsFile={pinned_hosts}', '-o', 'StrictHostKeyChecking=yes'])
    remote = f'{username}@{SFTP_HOST}'

    with TemporaryDirectory(prefix='.incoming-', dir=local_root) as temporary:
        staged = Path(temporary)
        database = staged / 'shopmail.db'
        if live:
            download_live(sftp, remote, staged)
        else:
            subprocess.run(
                [*sftp, '--', f'{remote}:/{BACKUP_PATH.as_posix()}', database.name],
                cwd=staged,
                check=True,
            )
        with read_only_database(database) as connection:
            verify_database(connection)
        shutil.copyfile(key_file, database.with_suffix('.api-key'))
        database.with_suffix('.api-key').chmod(0o600)
        staged.rename(destination)
    return destination / database.name


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    backup = commands.add_parser('snapshot', help='Run on the host from the SFTP root.')
    backup.add_argument('--db', type=Path, default=Path('shopmail.db'), help='Production DB_PATH.')
    download = commands.add_parser('pull', help='Run from the local project root.')
    download.add_argument('username', help='SFTP username shown in the hosting panel.')
    download.add_argument('--key', type=Path, default=Path('shopmail.api-key'))
    download.add_argument(
        '--live',
        action='store_true',
        help='Compare two SFTP copies of /shopmail.db when no backup is available.',
    )
    args = parser.parse_args()

    try:
        path = (
            snapshot(args.db)
            if args.command == 'snapshot'
            else pull(args.username, args.key, live=args.live)
        )
    except subprocess.CalledProcessError as error:
        parser.exit(1, error.stderr or f'SFTP exited with code {error.returncode}.\n')
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f'{error}\n')
    print(path)


if __name__ == '__main__':
    main()
