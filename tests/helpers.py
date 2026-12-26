import os
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path[:0] = [os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server")]
import clock  # noqa: E402,F401  (must come before anything that reads the time)
import fake_sites  # noqa: E402
from catchup import net  # noqa: E402
from catchup.config import Config  # noqa: E402
from catchup.guide import Guide  # noqa: E402
from catchup.web import handler  # noqa: E402

REAL_FETCH = net.fetch
time.sleep = lambda n: None     # the server pauses between requests; the tests needn't


def make_guide(tvh=None, sites=None, **env):
    """A guide loaded from the fake sites, with TVHeadend only if one is passed."""
    net.fetch = sites or fake_sites.Sites(REAL_FETCH)
    net.log = lambda *a: None
    if tvh:
        env = {"TVH_URL": tvh.url, "TVH_USER": "kodi", "TVH_PASS": "pw", **env}
    folder = tempfile.mkdtemp()
    guide = Guide(Config({"DB_PATH": os.path.join(folder, "guide.db"), **env}))
    guide.refresh()
    return guide


def serve(guide):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler(guide))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return "127.0.0.1:%d" % httpd.server_port


def past(guide, number, title):
    """The id of the latest showing of a programme that finished at least a day ago."""
    return guide.store.q("SELECT e.id FROM events e JOIN channels c ON c.key=e.chan WHERE c.number=? AND title=? "
                         "AND stop<? ORDER BY start DESC LIMIT 1", number, title, time.time() - 86400)[0]["id"]


def channel(guide, number):
    now = int(time.time())
    return next(c for c in guide.grid(now - 60, now + 60)["channels"] if c["number"] == number)


def coming(guide, number, title=None):
    """The next showing of a programme that hasn't started, or of anything on that channel."""
    return guide.store.q("SELECT e.id, e.title, e.start, e.stop FROM events e JOIN channels c ON c.key=e.chan "
                         "WHERE c.number=? AND start>? AND title LIKE ? ORDER BY start LIMIT 1",
                         number, fake_sites.NOW, title or "%")[0]
