"""Starts the guide server. Settings come from the environment: see .env.example."""
import sys
import threading
from http.server import ThreadingHTTPServer

from catchup.config import Config, ConfigError
from catchup.guide import Guide
from catchup.net import log
from catchup.web import handler


def main():
    try:
        config = Config()
    except ConfigError as x:
        sys.exit("Check your .env file: %s" % x)
    guide = Guide(config)
    threading.Thread(target=guide.run, daemon=True).start()
    log(config.summary())
    log("Guide server listening on port", config.port)
    ThreadingHTTPServer(("0.0.0.0", config.port), handler(guide)).serve_forever()


if __name__ == "__main__":
    main()
