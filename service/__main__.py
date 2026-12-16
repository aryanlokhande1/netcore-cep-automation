"""python -m service api | worker | admin ..."""
import logging
import os
import signal
import sys

from service.config import Config
from service.store import Store


def main(argv: list) -> int:
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    command, config = (argv or [""])[0], Config.from_env()
    if command == "worker":
        from service.worker import Worker
        from service.workflow import build_worker_adapter
        store = Store(config.database)
        worker = Worker(config, store, build_worker_adapter(config, store))
        for number in (signal.SIGTERM, signal.SIGINT):
            signal.signal(number, lambda *_: worker.stop())
        return worker.run()
    if command == "api":
        import uvicorn

        from service.api import create_app
        uvicorn.run(create_app(config, read_api_key()), host="0.0.0.0", port=8080, workers=1, server_header=False)
        return 0
    if command == "admin":
        from service import admin
        return admin.main(argv[1:], Store(config.database))
    print(__doc__, file=sys.stderr)
    return 2


def read_api_key() -> str:
    from pathlib import Path
    path = Path(os.environ.get("NETCORE_API_KEY_FILE", "/run/secrets/api_key"))
    try:
        key = path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        sys.exit("netcore-service: the API key file cannot be read")
    if len(key) < 32:
        sys.exit("netcore-service: the API key must have at least 32 characters")
    return key


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
