"""Start the HTTP API without Telegram polling."""

from app.dev import run_entrypoint

if __name__ == '__main__':
    run_entrypoint('api')
