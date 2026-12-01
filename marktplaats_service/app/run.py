"""Start the service: ``python run.py`` (settings: MP_* environment variables)."""

import logging
import time

from waitress import serve

from mp.api import build
from mp.config import Settings


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = Settings.from_env()
    app, _service, scheduler = build(settings)
    logging.getLogger("mp").info(
        "Listening on http://%s:%s (windowed fetch: %s, database: %s, time zone: %s)",
        settings.host, settings.port, "on" if settings.windowed_fetch else "off",
        settings.db_path, time.strftime("%Z"),
    )
    try:
        serve(app, host=settings.host, port=settings.port, threads=4)
    finally:
        scheduler.stop()


if __name__ == "__main__":
    main()
