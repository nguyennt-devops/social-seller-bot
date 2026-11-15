"""Persist API keys for display while keeping plaintext out of the database."""

import hashlib
import os
import re
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

API_KEY_PATTERN = re.compile(r'sk_[A-Za-z0-9_-]{43}')


def valid_api_key(value: str) -> bool:
    return API_KEY_PATTERN.fullmatch(value) is not None


class ApiKeyVault:
    def __init__(self, path: Path, *, require_existing: bool):
        self.path = path
        if not path.exists():
            if require_existing:
                raise RuntimeError(
                    'API key encryption file is missing; restore the original ' + path.name
                )
            # Publish a complete file atomically without overwriting a key
            # concurrently created by another bot/API process.
            descriptor, temporary_name = tempfile.mkstemp(
                prefix='.api-key-', suffix='.tmp', dir=path.parent
            )
            temporary = Path(temporary_name)
            try:
                with os.fdopen(descriptor, 'wb') as stream:
                    stream.write(Fernet.generate_key())
                    stream.flush()
                    os.fsync(stream.fileno())
                try:
                    os.link(temporary, path)
                except FileExistsError:
                    pass
            finally:
                temporary.unlink(missing_ok=True)
        try:
            self.cipher = Fernet(path.read_bytes())
        except (ValueError, OSError) as error:
            raise RuntimeError(
                'Cannot read API key encryption file; restore the original ' + path.name
            ) from error

    def encrypt(self, key: str) -> str:
        return self.cipher.encrypt(key.encode('utf-8')).decode('ascii')

    def decrypt(self, encrypted_key: str) -> str:
        try:
            key = self.cipher.decrypt(encrypted_key.encode('ascii')).decode('utf-8')
        except (InvalidToken, UnicodeError) as error:
            raise RuntimeError(
                'Cannot decrypt API key; restore the original encryption file and database'
            ) from error
        if not valid_api_key(key):
            raise RuntimeError('Stored API key has an unsupported format')
        return key


def hash_api_key(key: str) -> str:
    return hashlib.sha256(key.encode('utf-8')).hexdigest()
