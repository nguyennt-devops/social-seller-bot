"""Start the Telegram bot and its HTTP API."""

from app.core.dev_reloader import run_entrypoint

if __name__ == '__main__':
    run_entrypoint('bot')
