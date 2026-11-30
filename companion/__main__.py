"""Entry point: python -m companion."""

import logging
import signal
import threading
from typing import NoReturn

from companion import config
from companion.jellyfin import JellyfinClient
from companion.server import make_server
from companion.tracker import Tracker


def _exit(_signum: int, _frame: object) -> NoReturn:
    raise SystemExit(0)


def main() -> None:
    cfg = config.load()
    logging.basicConfig(
        level=cfg.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    tracker = Tracker(JellyfinClient(cfg.jellyfin_url, cfg.api_key), cfg)
    stop = threading.Event()
    threading.Thread(target=tracker.run, args=(stop,), name="poller", daemon=True).start()
    server = make_server(tracker, cfg.host, cfg.port)
    # `docker stop` sends SIGTERM: turn it into a clean exit of serve_forever().
    signal.signal(signal.SIGTERM, _exit)
    logging.getLogger("companion").info(
        "listening on http://%s:%d, following %s", cfg.host, cfg.port, cfg.jellyfin_url
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()


if __name__ == "__main__":
    main()
