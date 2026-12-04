"""Start the HTTP API without Telegram polling."""

from app.core.dev_reloader import run_entrypoint

if __name__ == '__main__':
    run_entrypoint('api')
