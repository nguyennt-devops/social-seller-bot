"""Per-request language context and translations of bot-owned text."""

import json
import re
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

LANGUAGES = frozenset({'vi', 'en'})
current_language: ContextVar[str] = ContextVar('language', default='vi')
ENGLISH: dict[str, str] = json.loads(
    Path(__file__).resolve().parents[1].joinpath('locales', 'en.json').read_text(encoding='utf-8')
)


def _error_templates():
    for source, translation in ENGLISH.items():
        # Match formatted validation messages from the storage/inventory layers.
        if '<' in source or '\n' in source:
            continue
        parts = re.split(r'(\{p\d+\})', source)
        if len(parts) > 1:
            pattern = ''.join(
                f'(?P<{part[1:-1]}>.+?)' if re.fullmatch(r'\{p\d+\}', part) else re.escape(part)
                for part in parts
            )
            yield re.compile(pattern), translation


ERROR_TEMPLATES = tuple(_error_templates())


@contextmanager
def using_language(language: str):
    token = current_language.set(language if language in LANGUAGES else 'vi')
    try:
        yield
    finally:
        current_language.reset(token)


def translate(source: str, **values) -> str:
    text = ENGLISH.get(source, source) if current_language.get() == 'en' else source
    return text.format(**values) if values else text


def translate_error(message: str) -> str:
    if current_language.get() != 'en':
        return message
    if message in ENGLISH:
        return ENGLISH[message]
    for pattern, translation in ERROR_TEMPLATES:
        match = pattern.fullmatch(message)
        if match:
            return translation.format(
                **{name: translate(value) for name, value in match.groupdict().items()}
            )
    return message
