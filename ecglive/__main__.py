"""Start the server:  .venv/bin/python -m ecglive [--port 8130] [--host 127.0.0.1] [--sim N]"""
import argparse
import errno
import logging
import sys

from aiohttp import web

from . import __version__, config
from .hub import Hub
from .names import Names
from .settings import Settings
from .server import make_app


def main():
    p = argparse.ArgumentParser(prog="ecglive", description="Live ECG of Polar H10 straps in the browser.")
    p.add_argument("--host", default=config.HOST, help=f"address to listen on (default {config.HOST}: this computer only)")
    p.add_argument("--port", type=int, default=config.PORT)
    p.add_argument("--sim", type=int, default=0, metavar="N", help="add N simulated straps (marked as simulated everywhere)")
    a = p.parse_args()
    if a.sim < 0:
        p.error("--sim must be >= 0")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    log = logging.getLogger("ecglive")
    if a.host not in ("127.0.0.1", "localhost", "::1"):
        log.warning("listening on %s: anyone on this network can open the pages and connect/disconnect straps (plain HTTP, no login)",
                    a.host)
    try:
        names, settings = Names(config.NAMES_FILE), Settings(config.SETTINGS_FILE)
    except ValueError as e:
        sys.exit(str(e))
    hub = Hub(names, settings)

    async def on_startup(_app):
        hub.add_sim(a.sim)
    app = make_app(hub)
    app.on_startup.append(on_startup)
    ready = f"ecglive {__version__}: open http://{'localhost' if a.host == '127.0.0.1' else a.host}:{a.port}/"
    try:
        web.run_app(app, host=a.host, port=a.port, print=lambda _msg: print(ready, flush=True), access_log=None)
    except OSError as e:
        if e.errno != errno.EADDRINUSE:
            raise
        sys.exit(f"Port {a.port} ist schon belegt (läuft EKG Live schon, oder ein anderes Programm?). Anderen Port wählen: sh run.sh --port 8131")


if __name__ == "__main__":
    main()
